from __future__ import annotations

import hashlib
import hmac

from fastapi import Request, Security
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from ..core.models import GEMINI_MODELS
from ..errors import FeatureNotImplemented, ModelForbidden, Unauthorized
from ..services.container import Services
from ..services.gateway import Gateway
from ..services.gemini import GeminiService

_INVALID_OR_MISSING_API_KEY = "invalid or missing API key"
_CUSTOMER_BEARER = HTTPBearer(
    auto_error=False, scheme_name="RouterBearer", description="Customer Router API key, not Muse cookies or an admin key."
)
_CUSTOMER_LEGACY_HEADER = APIKeyHeader(
    name="X-API-Key", auto_error=False, scheme_name="RouterLegacyApiKey",
    description="Legacy alternative to Authorization: Bearer. New clients should use Bearer.",
)


def get_services(request: Request) -> Services:
    return request.app.state.services


def submission_key(request: Request) -> str | None:
    """Scope retry tokens to the authenticated client. TaskManager hashes the value."""
    token = request.headers.get("idempotency-key", "").strip()
    return f"{request.state.key_id}:{token}" if token else None


def credential_scope(request: Request) -> str:
    """Same authenticated owner for files, jobs and results; static ids survive key rotation."""
    return hmac.new(_bearer(request).encode(), f"media-v2:{request.state.key_id}".encode(),
                    hashlib.sha256).hexdigest()


def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key", "").strip()


def _check(provided: str, expected: str) -> None:
    if not expected or not hmac.compare_digest(provided.encode(), expected.encode()):
        raise Unauthorized(_INVALID_OR_MISSING_API_KEY)


def _matches(provided: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(provided.encode(), expected.encode())


def _identify(request: Request, key_id: str, key_name: str) -> None:
    # Read by the request-log middleware.
    request.state.key_id = key_id
    request.state.key_name = key_name


def require_api_key(
    request: Request,
    _documented_bearer: HTTPAuthorizationCredentials | None = Security(_CUSTOMER_BEARER),
    _documented_legacy_key: str | None = Security(_CUSTOMER_LEGACY_HEADER),
) -> None:
    """Accept the admin key, the legacy single ``api_key``, or any active stored key."""
    # Keep the existing precedence and errors; optional security dependencies
    # make both accepted header transports explicit in live OpenAPI.
    svc = get_services(request)
    s = svc.settings
    provided = _bearer(request)
    if not provided:
        raise Unauthorized(_INVALID_OR_MISSING_API_KEY)

    # The admin key is a superset of the API key.
    if _matches(provided, s.admin_key):
        _identify(request, "admin", "admin")
        request.state.gemini_allowed = True
        request.state.edit_v1_allowed = True
        request.state.edit_v1_only = False
        svc.license.require_valid()
        return
    if _matches(provided, s.api_key):
        _identify(request, "legacy", "legacy")
        request.state.edit_v1_allowed = False
        request.state.edit_v1_only = False
        svc.license.require_valid()
        return
    key = svc.keys.verify(provided)
    if key is not None:
        if key.edit_v1:
            raise ModelForbidden("edit_v1 key is restricted to /v1/edit/* only")
        svc.keys.touch(key)
        _identify(request, key.id, key.name)
        request.state.gemini_allowed = key.gemini
        request.state.edit_v1_allowed = False
        request.state.edit_v1_only = False
        svc.license.require_valid()
        return

    raise Unauthorized(_INVALID_OR_MISSING_API_KEY)


def require_non_edit_v1_key(
    request: Request,
    _documented_bearer: HTTPAuthorizationCredentials | None = Security(_CUSTOMER_BEARER),
    _documented_legacy_key: str | None = Security(_CUSTOMER_LEGACY_HEADER),
) -> None:
    """Reject edit_v1-scoped service keys on generative media routes (/v1/images/*, /v1/videos*)."""
    require_api_key(request, _documented_bearer, _documented_legacy_key)
    if getattr(request.state, "edit_v1_only", False):
        message = "edit_v1-scoped API key cannot access generative image/video routes"
        raise ModelForbidden(message)


def require_edit_v1_key(
    request: Request,
    _documented_bearer: HTTPAuthorizationCredentials | None = Security(_CUSTOMER_BEARER),
    _documented_legacy_key: str | None = Security(_CUSTOMER_LEGACY_HEADER),
) -> None:
    """Require an API key with the ``edit_v1`` service scope (or the admin key)."""
    svc = get_services(request)
    s = svc.settings
    provided = _bearer(request)
    if not provided:
        raise Unauthorized(_INVALID_OR_MISSING_API_KEY)
    if _matches(provided, s.effective_admin_key):
        _identify(request, "admin", "admin")
        request.state.edit_v1_allowed = True
        request.state.edit_v1_only = False
        return
    key = svc.keys.verify(provided)
    if key is not None and key.edit_v1:
        svc.keys.touch(key)
        _identify(request, key.id, key.name)
        request.state.edit_v1_allowed = True
        request.state.edit_v1_only = True
        return
    if key is not None:
        message = "API key does not have edit_v1 scope"
        raise ModelForbidden(message)
    raise Unauthorized(_INVALID_OR_MISSING_API_KEY)


def conversation_key(request: Request, user: str | None) -> str | None:
    """The browser driver continues a muse.ai thread only for a non-empty key. Scoping
    ``user`` by the API key keeps two keys that send the same ``user`` apart."""
    if not user:
        return None
    return f"{getattr(request.state, 'key_id', '')}:{user}"


def gemini_allowed(request: Request) -> bool:
    return getattr(request.state, "gemini_allowed", False)


def require_gemini(svc: Services) -> GeminiService:
    if svc.gemini is None:
        message = "Gemini is disabled; set MUSE2API_GEMINI_ENABLED=true"
        raise FeatureNotImplemented(message)
    return svc.gemini


def chat_gateway(request: Request, svc: Services, model: str) -> Gateway:
    """The gateway that serves chat ``model``, once its accounts can take a request."""
    if model not in GEMINI_MODELS:
        svc.pool.require_ready("chat")
    return model_gateway(request, svc, model)


def model_gateway(request: Request, svc: Services, model: str) -> Gateway:
    """The gateway that serves ``model``, if this key may use it.

    Gemini runs on the owner's personal Google account, so only the admin key and
    keys the admin allowed reach it.
    """
    if model not in GEMINI_MODELS:
        return svc.gateway
    if not gemini_allowed(request):
        message = f"model '{model}' is not available for this API key"
        raise ModelForbidden(message)
    return require_gemini(svc).gateway


def require_admin_key(request: Request) -> None:
    svc = get_services(request)
    provided = _bearer(request)
    if provided:
        key = svc.keys.verify(provided)
        if key is not None and key.edit_v1:
            raise ModelForbidden("edit_v1 key is restricted to /v1/edit/* only")
    _check(provided, svc.settings.effective_admin_key)


def public_base(request: Request) -> str:
    base = get_services(request).settings.public_base
    return base.rstrip("/") if base else str(request.base_url).rstrip("/")

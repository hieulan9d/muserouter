"""Error hierarchy. Every error maps to an HTTP status and an OpenAI-style error body."""

from __future__ import annotations

from typing import Any


class Muse2APIError(Exception):
    status_code: int = 500
    error_type: str = "server_error"
    code: str = "internal_error"
    acceptance: str | None = None
    """``not_created`` once it is certain that nothing was made: the client may send again."""

    def __init__(self, message: str = "", *, code: str | None = None,
                 provider_code: str | None = None,
                 cooldown_until: float | None = None,
                 muse_message: str | None = None) -> None:
        super().__init__(message or self.__class__.__name__)
        self.message = message or self.__class__.__name__
        if code:
            self.code = code
        self.provider_code = provider_code
        self.cooldown_until = cooldown_until
        # What Muse itself said, for the client to show: one short line.
        words = " ".join((muse_message or "").split())
        self.muse_message = (words if len(words) <= 300 else words[:299].rstrip() + "…") or None

    def to_body(self) -> dict[str, Any]:
        err: dict[str, Any] = {"message": self.message, "type": self.error_type, "code": self.code}
        if self.provider_code:
            err["providerCode"] = self.provider_code
        if self.acceptance:
            err["acceptance"] = self.acceptance
        if self.muse_message:
            err["muse_message"] = self.muse_message
        return {"error": err}


# --- client side ---
class InvalidRequest(Muse2APIError):
    status_code = 400
    error_type = "invalid_request_error"
    code = "invalid_request"


class Unauthorized(Muse2APIError):
    status_code = 401
    error_type = "authentication_error"
    code = "invalid_api_key"


class LicenseError(Muse2APIError):
    status_code = 403
    error_type = "license_error"
    code = "license_required"


class ModelForbidden(Muse2APIError):
    status_code = 403
    error_type = "permission_error"
    code = "model_not_allowed"


class NotFound(Muse2APIError):
    status_code = 404
    error_type = "invalid_request_error"
    code = "not_found"


class FeatureNotImplemented(Muse2APIError):
    """Reserved endpoint or driver capability that has not been built yet."""

    status_code = 501
    error_type = "not_implemented"
    code = "not_implemented"


class Conflict(Muse2APIError):
    status_code = 409
    error_type = "invalid_request_error"
    code = "conflict"


class ProxyStoreError(Muse2APIError):
    """``proxies.json`` cannot be read."""

    code = "proxy_store_unreadable"


# --- capacity ---
class NoAccountAvailable(Muse2APIError):
    status_code = 503
    error_type = "server_error"
    code = "no_account_available"


# --- upstream (muse.ai) ---
class UpstreamError(Muse2APIError):
    """Generic upstream failure. ``retryable`` tells the service layer whether to fail over."""

    status_code = 502
    error_type = "upstream_error"
    code = "upstream_error"
    retryable: bool = True


class UpstreamAuthError(UpstreamError):
    """The account's session is invalid; the account should be marked invalid."""

    code = "upstream_auth_failed"


class UpstreamProxyError(UpstreamError):
    """The account's proxy cannot be used. The account cools down; its session is fine."""

    code = "upstream_proxy_failed"


class UpstreamQuotaError(UpstreamError):
    """The account ran out of quota; the account should cool down."""

    status_code = 429
    code = "upstream_quota_exhausted"
    video_only = False
    """Only video is used up; the account can still chat."""
    image_only = False
    """Only image creation is used up."""


class UpstreamTimeout(UpstreamError):
    status_code = 504
    code = "upstream_timeout"


class UpstreamRefused(UpstreamError):
    """Upstream answered but did not produce what was asked (e.g. text instead of an image)."""

    code = "upstream_refused"
    retryable = False

    def __init__(self, message: str = "", **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        # Another account can do it. After a send that also takes ``acceptance == "not_created"``.
        if self.code == "upstream_quota_exhausted":
            self.retryable = True


class AccountUnavailable(Muse2APIError):
    status_code = 503
    code = "account_unavailable"

    def __init__(self, *, category: str = "account") -> None:
        super().__init__("No account has fresh positive Muse readiness; no request dispatched.")
        self.category=category

    def to_body(self) -> dict[str, Any]:
        body = super().to_body()
        body["error"].update(category=self.category, acceptance="not_created")
        return body

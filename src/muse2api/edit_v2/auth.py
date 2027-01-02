"""Server-only scoped Bearer auth, signed Owner+MFA assertions, and payOS receipt verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from typing import Any

from fastapi import Request

from .models import BindingModel, EditV2Error, canonical_json, validate_opaque_ref

ALL_SCOPES: frozenset[str] = frozenset({
    "inventory.read",
    "lease.admin",
    "lease.billing",
    "skills.read",
    "skills.write",
    "projects.write",
    "jobs.read",
    "jobs.write",
    "results.read",
    "reconcile",
})

MFA_MAX_TTL_SECONDS = 300


@dataclass(frozen=True)
class AuthPrincipal:
    tenant: str
    scopes: frozenset[str]
    is_owner_token: bool
    key_id: str


def parse_token_registry(
    raw: str,
    fallback_admin_key: str,
    *,
    single_token: str = "",
) -> dict[str, AuthPrincipal]:
    """Build scoped token registry from JSON env ``MUSE2API_EDIT_V2_TOKENS``, single ``MUSE2API_EDIT_V2_TOKEN``, plus admin fallback."""
    registry: dict[str, AuthPrincipal] = {}
    if raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {}
        if isinstance(parsed, dict):
            for tok, info in parsed.items():
                if not isinstance(tok, str) or not tok.strip() or not isinstance(info, dict):
                    continue
                scopes_raw = info.get("scopes") or []
                scopes = frozenset(str(s) for s in scopes_raw if str(s) in ALL_SCOPES)
                registry[tok.strip()] = AuthPrincipal(
                    tenant=str(info.get("tenant") or "default"),
                    scopes=scopes,
                    is_owner_token=bool(info.get("owner", False)),
                    key_id=str(info.get("key_id") or "scoped"),
                )
    single_tok = os.environ.get("MUSE2API_EDIT_V2_TOKEN", "").strip() or single_token.strip()
    if single_tok and single_tok not in registry:
        registry[single_tok] = AuthPrincipal(
            tenant="museviral",
            scopes=ALL_SCOPES,
            is_owner_token=True,
            key_id="edit_v2_token",
        )
    if fallback_admin_key and fallback_admin_key not in registry:
        registry[fallback_admin_key] = AuthPrincipal(
            tenant="default",
            scopes=ALL_SCOPES,
            is_owner_token=True,
            key_id="admin_default",
        )
    return registry


def authenticate_bearer(request: Request, registry: dict[str, AuthPrincipal], required_scope: str) -> AuthPrincipal:
    """Validate Bearer token and required scope; fail closed with 401/403."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise EditV2Error(401, "UNAUTHENTICATED", "Missing Bearer token.")
    provided = auth[7:].strip()
    if not provided:
        raise EditV2Error(401, "UNAUTHENTICATED", "Empty Bearer token.")
    matched: AuthPrincipal | None = None
    for tok, principal in registry.items():
        if hmac.compare_digest(provided.encode("utf-8"), tok.encode("utf-8")):
            matched = principal
            break
    if matched is None:
        raise EditV2Error(401, "UNAUTHENTICATED", "Invalid Bearer token.")
    if required_scope and required_scope not in matched.scopes:
        raise EditV2Error(403, "SCOPE_DENIED", f"Missing required scope '{required_scope}'.")
    return matched


def build_signed_assertion(payload: dict[str, Any], secret: str) -> str:
    """Helper to build a base64url(json).hex_hmac_sha256 signed assertion (for tests/clients)."""
    body = canonical_json(payload).encode("utf-8")
    b64 = base64.urlsafe_b64encode(body).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_owner_mfa_assertion(
    request: Request,
    *,
    action: str,
    reason: str,
    secret: str,
    now: float,
    audience: str = "muserouter.edit.v2",
    consume_nonce: Any = None,
) -> dict[str, Any]:
    """Verify signed Owner+MFA assertion header ``X-Owner-MFA-Assertion``."""
    raw = (request.headers.get("x-owner-mfa-assertion") or "").strip()
    if not raw or "." not in raw:
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Missing or malformed X-Owner-MFA-Assertion header.")
    if not secret:
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Owner MFA verification secret is not configured.")
    b64, sig = raw.rsplit(".", 1)
    expected_sig = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig.lower(), expected_sig.lower()):
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Invalid Owner+MFA assertion signature.")
    pad = "=" * ((4 - len(b64) % 4) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
    except Exception as exc:
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Unreadable Owner+MFA assertion payload.") from exc
    if not isinstance(claims, dict):
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Invalid Owner+MFA claims.")
    if claims.get("audience") != audience:
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Owner+MFA assertion audience mismatch.")
    if claims.get("action") != action:
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", f"Owner+MFA assertion action mismatch (expected '{action}').")
    exp = claims.get("exp")
    iat = claims.get("iat")
    if not isinstance(exp, (int, float)) or not isinstance(iat, (int, float)):
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Owner+MFA assertion missing exp/iat.")
    if exp <= now or (exp - iat) > MFA_MAX_TTL_SECONDS or iat > now + 30:
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Owner+MFA assertion expired or TTL exceeds 5 minutes.")
    nonce = claims.get("nonce")
    if not isinstance(nonce, str) or len(nonce) < 8 or len(nonce) > 128:
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Owner+MFA assertion missing valid nonce.")
    expected_reason_hash = "sha256:" + hashlib.sha256((reason or "").encode("utf-8")).hexdigest()
    if claims.get("reason_hash") != expected_reason_hash:
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Owner+MFA assertion reason_hash mismatch.")
    if consume_nonce is not None and not consume_nonce(nonce, float(exp)):
        raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Owner+MFA assertion nonce already used.")
    return claims


def verify_signed_payos_receipt(
    payload: dict[str, Any],
    *,
    secret: str,
    order_ref: str | None = None,
    receipt_ref: str | None = None,
) -> dict[str, Any]:
    """Verify HMAC-SHA256 signed payOS receipt for billing bind/renew."""
    sig_token = str(payload.get("payos_receipt_signature") or "").strip()
    if not sig_token or "." not in sig_token:
        raise EditV2Error(403, "SCOPE_DENIED", "Missing signed payOS receipt proof (payos_receipt_signature).")
    if not secret:
        raise EditV2Error(403, "SCOPE_DENIED", "payOS receipt verification secret is not configured.")
    b64, sig = sig_token.rsplit(".", 1)
    expected = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig.lower(), expected.lower()):
        raise EditV2Error(403, "SCOPE_DENIED", "Invalid payOS receipt signature.")
    pad = "=" * ((4 - len(b64) % 4) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
    except Exception as exc:
        raise EditV2Error(422, "INVALID_SCHEMA", "Malformed payOS receipt payload.") from exc
    if not isinstance(claims, dict):
        raise EditV2Error(422, "INVALID_SCHEMA", "Invalid payOS receipt claims.")
    if order_ref and claims.get("order_ref") != order_ref:
        raise EditV2Error(409, "REVIEW_REQUIRED", "payOS receipt order_ref mismatch.")
    if receipt_ref and claims.get("receipt_ref") != receipt_ref:
        raise EditV2Error(409, "REVIEW_REQUIRED", "payOS receipt receipt_ref mismatch.")
    return claims


def extract_scoped_binding_headers(request: Request) -> BindingModel:
    """Extract mandatory X-Edit-Account, X-Edit-Lease, X-Edit-Generation headers for scoped GETs."""
    acc = (request.headers.get("x-edit-account") or "").strip()
    lease = (request.headers.get("x-edit-lease") or "").strip()
    gen_raw = (request.headers.get("x-edit-generation") or "").strip()
    if not acc or not lease or not gen_raw:
        raise EditV2Error(400, "BINDING_MISMATCH", "Missing X-Edit-Account, X-Edit-Lease, or X-Edit-Generation header.")
    validate_opaque_ref(acc, "X-Edit-Account")
    validate_opaque_ref(lease, "X-Edit-Lease")
    try:
        gen = int(gen_raw)
    except ValueError as exc:
        raise EditV2Error(400, "BINDING_MISMATCH", "X-Edit-Generation must be an integer >= 1.") from exc
    if gen < 1:
        raise EditV2Error(400, "BINDING_MISMATCH", "X-Edit-Generation must be >= 1.")
    return BindingModel(account_ref=acc, lease_ref=lease, generation=gen)


def default_mfa_secret(admin_key: str, *, configured: str = "") -> str:
    return (
        os.environ.get("MUSE2API_EDIT_V2_MFA_SECRET", "").strip()
        or os.environ.get("MUSE2API_EDIT_MFA_SECRET", "").strip()
        or configured.strip()
        or admin_key
    )


def default_payos_secret(admin_key: str, *, configured: str = "") -> str:
    return (
        os.environ.get("MUSE2API_EDIT_V2_PAYOS_SECRET", "").strip()
        or os.environ.get("MUSE2API_EDIT_PAYOS_SECRET", "").strip()
        or configured.strip()
        or admin_key
    )

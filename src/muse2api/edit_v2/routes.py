"""FastAPI router for Muse Edit Pro V3.1 (/v2/edit)."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError

from ..api.deps import get_services
from ..services.container import Services
from ..services.request_log import current_record
from .auth import (
    AuthPrincipal,
    authenticate_bearer,
    default_mfa_secret,
    default_payos_secret,
    extract_scoped_binding_headers,
    parse_token_registry,
    verify_owner_mfa_assertion,
)
from .models import EditV2Error, RequestEnvelope, make_response_envelope
from .service import EditV2Service

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/edit", tags=["edit-v2"])

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _req_id(request: Request) -> str:
    return (request.headers.get("x-request-id") or "").strip() or f"req_{secrets.token_hex(8)}"


def _svc(svc: Services) -> EditV2Service:
    edit_v2 = getattr(svc, "edit_v2", None)
    if edit_v2 is None:
        raise EditV2Error(503, "EXECUTOR_UNAVAILABLE", "Edit V2 service is not initialized.")
    return edit_v2


def _auth(request: Request, svc: Services, scope: str) -> AuthPrincipal:
    raw_tokens = os.environ.get("MUSE2API_EDIT_V2_TOKENS", "").strip() or svc.settings.edit_v2_tokens
    registry = parse_token_registry(
        raw_tokens,
        svc.settings.effective_admin_key,
        single_token=svc.settings.edit_v2_token,
    )
    principal = authenticate_bearer(request, registry, scope)
    request.state.key_id = principal.key_id
    request.state.key_name = principal.tenant
    request.state.model = "muse-edit-v2"
    if (acc_hdr := (request.headers.get("x-edit-account") or "").strip()) and (rec := current_record.get()) is not None:
        rec["account_id"] = acc_hdr
    return principal


def _require_mfa(request: Request, svc: Services, edit: EditV2Service, action: str, reason: str) -> dict[str, Any]:
    secret = default_mfa_secret(
        svc.settings.effective_admin_key,
        configured=svc.settings.edit_v2_mfa_secret or svc.settings.edit_mfa_secret,
    )
    return verify_owner_mfa_assertion(
        request,
        action=action,
        reason=reason,
        secret=secret,
        now=edit.clock(),
        consume_nonce=lambda n, exp: edit.store.consume_mfa_nonce(n, exp, now=edit.clock()),
    )


def _parse_envelope(raw: Any) -> RequestEnvelope:
    try:
        env = RequestEnvelope.model_validate(raw)
    except ValidationError as exc:
        raise EditV2Error(422, "INVALID_SCHEMA", f"Invalid V2 request envelope: {exc.errors()[0]['msg']}") from exc
    if env.binding is not None and (rec := current_record.get()) is not None:
        rec["account_id"] = env.binding.account_ref
    return env


def _error_response(exc: EditV2Error, request_id: str) -> JSONResponse:
    headers = {"X-Request-Id": request_id, "Cache-Control": "no-store"}
    if exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(
        content=make_response_envelope(state="error", error=exc.to_error_dict(request_id)),
        status_code=exc.status_code,
        headers=headers,
    )


def _ok(body: dict[str, Any], status_code: int, request_id: str) -> JSONResponse:
    return JSONResponse(
        content=body,
        status_code=status_code,
        headers={"X-Request-Id": request_id, "Cache-Control": "no-store"},
    )


@router.get("/capabilities")
async def edit_v2_capabilities(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        _auth(request, svc, "inventory.read")
        edit = _svc(svc)
        return _ok(await edit.get_capabilities(), 200, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.get("/openapi.json")
async def edit_v2_openapi(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        _auth(request, svc, "inventory.read")
        full = request.app.openapi()
        v2_paths = {p: spec for p, spec in (full.get("paths") or {}).items() if p.startswith("/v2/edit")}
        doc = {
            "openapi": full.get("openapi", "3.1.0"),
            "info": {
                "title": "MuseRouter Edit Pro V3.1 API",
                "version": "2.0.0-V3.1",
            },
            "paths": v2_paths,
            "components": full.get("components", {}),
        }
        return JSONResponse(content=doc, status_code=200, headers={"X-Request-Id": rid, "Cache-Control": "no-store"})
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 1. List accounts ----
@router.get("/accounts")
async def edit_v2_list_accounts(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
    cursor: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=100),
    state: str | None = Query(default=None, max_length=32),
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "inventory.read")
        edit = _svc(svc)
        return _ok(edit.list_accounts(principal, cursor=cursor, limit=limit, state=state), 200, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 2. Availability & account status ----
@router.get("/availability")
async def edit_v2_availability(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        _auth(request, svc, "inventory.read")
        edit = _svc(svc)
        return _ok(edit.get_availability(), 200, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.get("/accounts/{account_ref}/status")
async def edit_v2_account_status(
    account_ref: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "inventory.read")
        binding = extract_scoped_binding_headers(request)
        edit = _svc(svc)
        return _ok(edit.get_account_status(principal, account_ref, binding), 200, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 3. Dedicated grant / reserve / bind ----
@router.post("/accounts/grant")
async def edit_v2_grant_account(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.admin")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        _require_mfa(request, svc, edit, "accounts.grant", str(env.payload.get("reason") or ""))
        code, body = edit.grant_account(principal, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.post("/accounts/reserve")
async def edit_v2_reserve_account(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.billing")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        code, body = edit.reserve_account(principal, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.post("/accounts/bind")
async def edit_v2_bind_account(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.billing")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        edit.payos_secret = edit.payos_secret or default_payos_secret(svc.settings.effective_admin_key)
        code, body = edit.bind_account(principal, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 4. Renew ----
@router.post("/accounts/{account_ref}/renew")
async def edit_v2_renew_account(
    account_ref: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        raw_tokens = os.environ.get("MUSE2API_EDIT_V2_TOKENS", "")
        registry = parse_token_registry(raw_tokens, svc.settings.effective_admin_key)
        principal = authenticate_bearer(request, registry, "")
        if "lease.billing" not in principal.scopes and "lease.admin" not in principal.scopes:
            raise EditV2Error(403, "SCOPE_DENIED", "Renew requires lease.billing or lease.admin scope.")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        edit.payos_secret = edit.payos_secret or default_payos_secret(svc.settings.effective_admin_key)
        mfa_verified = False
        if request.headers.get("x-owner-mfa-assertion"):
            if "lease.admin" not in principal.scopes:
                raise EditV2Error(403, "SCOPE_DENIED", "MFA renew requires lease.admin scope.")
            _require_mfa(request, svc, edit, "accounts.renew", str(env.payload.get("reason") or ""))
            mfa_verified = True
        code, body = edit.renew_account(principal, account_ref, env, mfa_verified=mfa_verified)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 5. Suspend ----
@router.post("/accounts/{account_ref}/suspend")
async def edit_v2_suspend_account(
    account_ref: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.admin")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        _require_mfa(request, svc, edit, "accounts.suspend", str(env.payload.get("reason") or ""))
        code, body = await edit.suspend_account(principal, account_ref, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 6. Restore ----
@router.post("/accounts/{account_ref}/restore")
async def edit_v2_restore_account(
    account_ref: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.admin")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        _require_mfa(request, svc, edit, "accounts.restore", str(env.payload.get("reason") or ""))
        code, body = edit.restore_account(principal, account_ref, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 7. Revoke ----
@router.post("/accounts/{account_ref}/revoke")
async def edit_v2_revoke_account(
    account_ref: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.admin")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        _require_mfa(request, svc, edit, "accounts.revoke", str(env.payload.get("reason") or ""))
        code, body = await edit.revoke_account(principal, account_ref, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 8. Cleanup request, status, finalize ----
@router.post("/accounts/{account_ref}/cleanup")
async def edit_v2_cleanup_request(
    account_ref: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.admin")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        _require_mfa(request, svc, edit, "accounts.cleanup.request", str(env.payload.get("reason") or ""))
        code, body = await edit.request_cleanup(principal, account_ref, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.get("/accounts/{account_ref}/cleanup/{cleanup_id}")
async def edit_v2_cleanup_status(
    account_ref: str,
    cleanup_id: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.admin")
        binding = extract_scoped_binding_headers(request)
        edit = _svc(svc)
        return _ok(edit.get_cleanup_status(principal, account_ref, cleanup_id, binding), 200, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.post("/accounts/{account_ref}/cleanup/{cleanup_id}/finalize")
async def edit_v2_cleanup_finalize(
    account_ref: str,
    cleanup_id: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.admin")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        _require_mfa(request, svc, edit, "accounts.cleanup.finalize", str(env.payload.get("reason") or cleanup_id))
        code, body = edit.finalize_cleanup(principal, account_ref, cleanup_id, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 9 & 10. Skills sync & readback ----
@router.put("/accounts/{account_ref}/skills")
async def edit_v2_sync_skills(
    account_ref: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "skills.write")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        code, body = await edit.sync_skills(principal, account_ref, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.get("/accounts/{account_ref}/skills")
async def edit_v2_readback_skills(
    account_ref: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "skills.read")
        binding = extract_scoped_binding_headers(request)
        edit = _svc(svc)
        return _ok(await edit.readback_skills(principal, account_ref, binding), 200, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 11. Projects, Assets, Multilayer Render ----
@router.post("/projects")
async def edit_v2_create_project(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "projects.write")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        code, body = edit.create_project(principal, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.get("/projects/{project_id}")
async def edit_v2_get_project(
    project_id: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "projects.write")
        binding = extract_scoped_binding_headers(request)
        edit = _svc(svc)
        return _ok(edit.get_project(principal, project_id, binding), 200, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.post("/projects/{project_id}/assets")
async def edit_v2_upload_asset(
    project_id: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
    metadata: Annotated[str, Form(...)],
    file: Annotated[UploadFile, File(...)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "projects.write")
        try:
            env = _parse_envelope(json.loads(metadata))
        except ValueError as exc:
            raise EditV2Error(422, "INVALID_SCHEMA", "metadata form field must be valid JSON.") from exc
        file_bytes = await file.read()
        edit = _svc(svc)
        code, body = edit.upload_asset(principal, project_id, env, file_bytes)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


@router.post("/jobs")
async def edit_v2_submit_job(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "jobs.write")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        code, body = await edit.submit_job(principal, env, request_id=rid)
        if isinstance(body, dict) and body.get("remote_id"):
            request.state.task_id = str(body["remote_id"])
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 12. Progress ----
@router.get("/jobs/{job_id}")
async def edit_v2_job_progress(
    job_id: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "jobs.read")
        binding = extract_scoped_binding_headers(request)
        edit = _svc(svc)
        return _ok(edit.get_job_progress(principal, job_id, binding), 200, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 13. Cancel ----
@router.post("/jobs/{job_id}/cancel")
async def edit_v2_cancel_job(
    job_id: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "jobs.write")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        code, body = await edit.cancel_job(principal, job_id, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 14. Result (with Range 200/206 + binding recheck on every request) ----
@router.get("/jobs/{job_id}/result")
async def edit_v2_job_result(
    job_id: str,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
    asset_id: str = Query(..., min_length=1, max_length=128),
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "results.read")
        binding = extract_scoped_binding_headers(request)
        edit = _svc(svc)
        meta = edit.resolve_job_result(principal, job_id, asset_id, binding)
        path: Path = meta["path"]
        total_size = int(meta["bytes"])
        sha256 = str(meta["sha256"])
        mime = str(meta["mime_type"])
        base_headers = {
            "ETag": f'"sha256:{sha256}"',
            "X-Content-SHA256": f"sha256:{sha256}",
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Request-Id": rid,
        }

        range_hdr = (request.headers.get("range") or "").strip()
        start = 0
        end = total_size - 1
        status_code = 200
        if range_hdr:
            m = _RANGE_RE.match(range_hdr)
            if not m:
                raise EditV2Error(416, "INVALID_SCHEMA", "Invalid Range header.")
            s_raw, e_raw = m.group(1), m.group(2)
            if s_raw == "" and e_raw == "":
                raise EditV2Error(416, "INVALID_SCHEMA", "Empty Range header.")
            if s_raw == "":
                suffix = int(e_raw)
                start = max(0, total_size - suffix)
                end = total_size - 1
            else:
                start = int(s_raw)
                end = int(e_raw) if e_raw != "" else total_size - 1
            if start >= total_size or end < start:
                raise EditV2Error(416, "INVALID_SCHEMA", "Requested Range not satisfiable.")
            end = min(end, total_size - 1)
            status_code = 206
            base_headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"

        length = end - start + 1
        base_headers["Content-Length"] = str(length)

        def _iter_bytes():
            with path.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return StreamingResponse(_iter_bytes(), status_code=status_code, media_type=mime, headers=base_headers)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- 15. Reconcile lost ACK ----
@router.post("/lookup")
async def edit_v2_lookup(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "reconcile")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        code, body = edit.lookup_receipt(principal, env)
        return _ok(body, code, rid)
    except EditV2Error as exc:
        return _error_response(exc, rid)


# ---- Sandbox fixture reset (sandbox environment only, Owner+MFA) ----
@router.post("/sandbox/reset")
async def edit_v2_sandbox_reset(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> Response:
    rid = _req_id(request)
    try:
        principal = _auth(request, svc, "lease.admin")
        env = _parse_envelope(await request.json())
        edit = _svc(svc)
        if edit.executor.environment != "sandbox":
            raise EditV2Error(403, "SCOPE_DENIED", "Sandbox reset is only allowed when environment=sandbox.")
        _require_mfa(request, svc, edit, "sandbox.reset", str(env.payload.get("reason") or "sandbox_reset"))
        count = int(env.payload.get("account_count", 10))
        if not 1 <= count <= 100:
            raise EditV2Error(422, "INVALID_SCHEMA", "account_count must be in 1..100.")
        refs = edit.store.seed_sandbox_accounts(count=count, reset=True, now=edit.clock())
        return _ok(
            make_response_envelope(
                idempotency_key=env.idempotency_key,
                state="OK",
                data={"seeded_accounts": refs, "count": len(refs)},
            ),
            200,
            rid,
        )
    except EditV2Error as exc:
        return _error_response(exc, rid)

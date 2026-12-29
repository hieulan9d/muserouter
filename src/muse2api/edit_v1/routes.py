"""FastAPI routes for Muse Edit V1 (ME-1.0): ``/v1/edit/*`` and ``/admin/edit/*``."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from ..accounts.model import Account
from ..api.deps import get_services, require_admin_key, require_edit_v1_key
from ..services.container import Services
from ..upstream.muse import missing_session_cookies
from .models import (
    BindingRef,
    EditErrorCode,
    EditV1Error,
    EnvelopeRequest,
    HealthState,
    LifecycleState,
)
from .service import EditV1Service

_PROXY_HEADERS: tuple[str, ...] = (
    "cf-connecting-ip",
    "x-forwarded-for",
    "x-real-ip",
    "cf-ray",
)
_LOCAL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
_POOL_UI_PATH = Path(__file__).resolve().with_name("pool_ui.html")


def _require_local_loopback(request: Request) -> None:
    """Strictly restrict local Edit Pool UI and Admin APIs to loopback (127.0.0.1).

    Rejects with HTTP 404 if ANY reverse-proxy/Cloudflare Tunnel header is present
    or if the peer IP is not loopback.
    """
    for header_name in _PROXY_HEADERS:
        if request.headers.get(header_name):
            raise HTTPException(status_code=404, detail="Not Found")
    host = (request.client.host if request.client else "").strip().lower()
    if host not in _LOCAL_HOSTS:
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(
    prefix="/v1/edit",
    tags=["edit-v1"],
    dependencies=[Depends(require_edit_v1_key)],
)

admin_router = APIRouter(
    prefix="/admin/edit",
    tags=["admin-edit-v1"],
    dependencies=[Depends(_require_local_loopback), Depends(require_admin_key)],
)

ui_router = APIRouter(
    tags=["admin-edit-v1-ui"],
    dependencies=[Depends(_require_local_loopback)],
)

_STREAM_CHUNK_BYTES = 256 * 1024


def _edit_service(svc: Services) -> EditV1Service:
    return svc.edit_v1


def _service_scope(request: Request) -> str:
    return str(getattr(request.state, "key_id", "default") or "default")


def _parse_binding_headers(
    x_edit_account: str | None = Header(default=None, alias="X-Edit-Account"),
    x_edit_lease: str | None = Header(default=None, alias="X-Edit-Lease"),
    x_edit_generation: str | None = Header(default=None, alias="X-Edit-Generation"),
) -> BindingRef:
    if not x_edit_account or not x_edit_lease or not x_edit_generation:
        raise EditV1Error(
            EditErrorCode.BINDING_MISMATCH,
            "Headers X-Edit-Account, X-Edit-Lease, and X-Edit-Generation are required.",
        )
    try:
        gen = int(x_edit_generation)
        if gen < 1:
            raise ValueError("generation must be >= 1")
        return BindingRef(
            account_ref=x_edit_account.strip(),
            lease_ref=x_edit_lease.strip(),
            generation=gen,
        )
    except (ValueError, ValidationError) as exc:
        raise EditV1Error(
            EditErrorCode.BINDING_MISMATCH,
            f"Invalid binding headers: {exc}",
        ) from None


def _require_idempotency_header(
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> str:
    key = (idempotency_key or "").strip()
    if not key:
        raise EditV1Error(
            EditErrorCode.INVALID_REQUEST,
            "Header Idempotency-Key is required.",
        )
    return key


def _error_response(
    exc: EditV1Error,
    *,
    binding: BindingRef | None = None,
    idempotency_key: str | None = None,
) -> JSONResponse:
    return JSONResponse(
        exc.to_envelope(binding=binding, idempotency_key=idempotency_key),
        status_code=exc.status_code,
    )


async def _upload_chunks(upload: UploadFile) -> AsyncIterator[bytes]:
    while True:
        chunk = await upload.read(_STREAM_CHUNK_BYTES)
        if not chunk:
            break
        yield chunk


def _file_chunks(path: Path) -> AsyncIterator[bytes]:
    async def _gen() -> AsyncIterator[bytes]:
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                yield chunk

    return _gen()


# ------------------------------------------------------------------ /v1/edit/*
@router.get("/openapi.yaml")
async def get_edit_openapi_yaml(
    _auth: None = Depends(require_edit_v1_key),
) -> Response:
    spec_path = Path(__file__).resolve().parents[3] / "docs" / "edit-v1" / "openapi-edit-v1.yaml"
    if not spec_path.is_file():
        return JSONResponse({"error": "openapi-edit-v1.yaml not found"}, status_code=404)
    return Response(content=spec_path.read_text(encoding="utf-8"), media_type="application/yaml")


@router.get("/openapi.json")
async def get_edit_openapi_json(
    _auth: None = Depends(require_edit_v1_key),
) -> JSONResponse:
    import yaml

    spec_path = Path(__file__).resolve().parents[3] / "docs" / "edit-v1" / "openapi-edit-v1.yaml"
    if not spec_path.is_file():
        return JSONResponse({"error": "openapi-edit-v1.yaml not found"}, status_code=404)
    return JSONResponse(yaml.safe_load(spec_path.read_text(encoding="utf-8")))


@router.get("/capabilities")
async def get_capabilities(
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    return _edit_service(svc).capabilities()


@router.post("/accounts/reserve")
async def reserve_account(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).reserve(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.post("/accounts/grant-manual")
async def grant_manual_account(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).grant_manual(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.post("/accounts/bind")
async def bind_account(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).bind(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.post("/accounts/renew")
async def renew_account(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).renew(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.post("/accounts/suspend")
async def suspend_account(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).suspend(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.post("/accounts/release")
async def release_account(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).release(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.get("/accounts/status")
async def get_account_status(
    binding: Annotated[BindingRef, Depends(_parse_binding_headers)],
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).status(binding)
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=binding)


@router.post("/projects")
async def create_project(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).create_project(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str,
    binding: Annotated[BindingRef, Depends(_parse_binding_headers)],
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).get_project(binding, project_id)
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=binding)


@router.delete("/projects/{project_id}")
async def delete_project(
    project_id: str,
    request: Request,
    binding: Annotated[BindingRef, Depends(_parse_binding_headers)],
    idempotency_key: Annotated[str, Depends(_require_idempotency_header)],
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).delete_project(
            binding,
            project_id,
            idempotency_key=idempotency_key,
            service_scope=_service_scope(request),
        )
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=binding, idempotency_key=idempotency_key)


@router.post("/assets")
async def upload_asset(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
    metadata: Annotated[str, Form(...)],
    file: Annotated[UploadFile, File(...)],
) -> JSONResponse:
    envelope: EnvelopeRequest | None = None
    try:
        try:
            raw_meta = json.loads(metadata)
        except json.JSONDecodeError as exc:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                f"Invalid JSON in multipart metadata field: {exc}",
            ) from None
        try:
            envelope = EnvelopeRequest.model_validate(raw_meta)
        except ValidationError as exc:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                f"Invalid metadata envelope: {exc}",
            ) from None
        if envelope.binding is None:
            raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Asset upload requires a binding.")
        payload = envelope.payload
        if "url" in payload or "remote_url" in payload or "source_url" in payload:
            raise EditV1Error(
                EditErrorCode.OPERATION_FORBIDDEN,
                "Arbitrary remote URLs are forbidden; stream bytes via multipart file.",
            )
        project_id = str(payload.get("project_id") or "").strip()
        kind = str(payload.get("kind") or "").strip()
        declared_bytes = payload.get("bytes")
        declared_sha256 = str(payload.get("sha256") or "").strip().lower()
        filename = str(payload.get("filename") or file.filename or "upload.bin").strip()
        content_type = str(
            payload.get("mime_type") or payload.get("content_type") or file.content_type or "application/octet-stream",
        ).strip()
        if not project_id or not kind or not declared_sha256 or not isinstance(declared_bytes, int) or declared_bytes <= 0:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                "metadata.payload must include project_id, kind, bytes (>0), and sha256.",
            )
        res = await _edit_service(svc).upload_asset(
            binding=envelope.binding,
            idempotency_key=envelope.idempotency_key,
            project_id=project_id,
            kind=kind,
            filename=filename,
            content_type=content_type,
            declared_bytes=declared_bytes,
            declared_sha256=declared_sha256,
            chunks=_upload_chunks(file),
            service_scope=_service_scope(request),
        )
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(
            exc,
            binding=envelope.binding if envelope else None,
            idempotency_key=envelope.idempotency_key if envelope else None,
        )
    finally:
        await file.close()


@router.delete("/assets/{asset_id}")
async def delete_asset(
    asset_id: str,
    request: Request,
    binding: Annotated[BindingRef, Depends(_parse_binding_headers)],
    idempotency_key: Annotated[str, Depends(_require_idempotency_header)],
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).delete_asset(
            binding,
            asset_id,
            idempotency_key=idempotency_key,
            service_scope=_service_scope(request),
        )
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=binding, idempotency_key=idempotency_key)


@router.post("/context/sync")
async def sync_context(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).sync_context(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.post("/jobs")
async def submit_job(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).submit_job(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=202)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.post("/lookup")
async def lookup_operation(
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).lookup(body, service_scope=_service_scope(request))
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: str,
    binding: Annotated[BindingRef, Depends(_parse_binding_headers)],
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = _edit_service(svc).get_job(binding, job_id)
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=binding)


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(
    job_id: str,
    body: EnvelopeRequest,
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        res = await _edit_service(svc).cancel_job(
            body,
            job_id,
            service_scope=_service_scope(request),
        )
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc, binding=body.binding, idempotency_key=body.idempotency_key)


@router.get("/jobs/{job_id}/result", response_model=None)
async def download_job_result(
    job_id: str,
    binding: Annotated[BindingRef, Depends(_parse_binding_headers)],
    svc: Annotated[Services, Depends(get_services)],
    asset_id: Annotated[str | None, Query()] = None,
) -> StreamingResponse | JSONResponse:
    try:
        edit_svc = _edit_service(svc)
        resolved_asset_id = asset_id
        if not resolved_asset_id:
            job_env = edit_svc.get_job(binding, job_id)
            outputs = (job_env.get("data") or {}).get("outputs") or []
            if len(outputs) == 1 and outputs[0].get("asset_id"):
                resolved_asset_id = str(outputs[0]["asset_id"])
            else:
                raise EditV1Error(
                    EditErrorCode.INVALID_REQUEST,
                    "Query parameter 'asset_id' is required to select the output artifact.",
                )
        info = edit_svc.get_job_result(binding, job_id, resolved_asset_id)
        headers = {
            "Content-Length": str(info.size_bytes),
            "X-Content-SHA256": info.sha256,
            "X-Edit-Asset-Id": resolved_asset_id,
            "Content-Disposition": f'attachment; filename="{info.filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        }
        return StreamingResponse(
            _file_chunks(info.path),
            media_type=info.mime,
            headers=headers,
        )
    except EditV1Error as exc:
        return _error_response(exc, binding=binding)


# ------------------------------------------------------------------ /admin/edit/*
class AdminAccountRegister(BaseModel):
    account_ref: str = Field(min_length=1, max_length=128)
    label: str = Field(default="", max_length=200)
    lifecycle_state: LifecycleState = LifecycleState.AVAILABLE
    health_state: HealthState = HealthState.OK
    quota: dict[str, Any] | None = None


class AdminHealthUpdate(BaseModel):
    health_state: HealthState
    reason: str = Field(default="", max_length=300)


class AdminCleanupTransition(BaseModel):
    target: LifecycleState
    clean_proof: dict[str, Any] | str | None = Field(default=None)
    error_message: str | None = Field(default=None, max_length=500)


class AdminAccountImport(BaseModel):
    label: str = Field(default="", max_length=200)
    cookies: dict[str, str] | list[dict[str, Any]] | str
    proxy_id: str = Field(default="", max_length=128)
    account_ref: str | None = Field(default=None, max_length=128)


def _parse_import_cookies(raw: dict[str, str] | list[dict[str, Any]] | str) -> tuple[dict[str, str], dict[str, int]]:
    """Parse dict, cookie-export list, raw Cookie header string, or plain hatch_sess value."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "cookies must not be empty.")
        if text.startswith("{") or text.startswith("["):
            try:
                parsed_json = json.loads(text)
            except json.JSONDecodeError as exc:
                raise EditV1Error(EditErrorCode.INVALID_REQUEST, f"Invalid cookies JSON: {exc}") from None
            if isinstance(parsed_json, (dict, list)):
                return _parse_import_cookies(parsed_json)
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "Invalid cookies JSON structure.")
        if "=" in text:
            cookies: dict[str, str] = {}
            for part in text.split(";"):
                item = part.strip()
                if not item or "=" not in item:
                    continue
                k, _, v = item.partition("=")
                k, v = k.strip(), v.strip()
                if k and v:
                    cookies[k] = v
            return cookies, {}
        return {"hatch_sess": text}, {}
    if isinstance(raw, dict):
        return {str(k).strip(): str(v).strip() for k, v in raw.items() if str(k).strip() and str(v).strip()}, {}
    if isinstance(raw, list):
        cookies_out: dict[str, str] = {}
        expires_out: dict[str, int] = {}
        for entry in raw:
            if not isinstance(entry, dict) or not entry.get("name"):
                raise EditV1Error(EditErrorCode.INVALID_REQUEST, "Each cookie list entry must have 'name' and 'value'.")
            name = str(entry["name"]).strip()
            val = str(entry.get("value", "")).strip()
            if name and val:
                cookies_out[name] = val
                if entry.get("expirationDate") is not None:
                    try:
                        expires_out[name] = int(float(entry["expirationDate"]))
                    except (TypeError, ValueError):
                        pass
        return cookies_out, expires_out
    raise EditV1Error(EditErrorCode.INVALID_REQUEST, "Unsupported cookies format.")


@ui_router.get("/edit-pool", response_class=HTMLResponse)
async def edit_pool_ui() -> HTMLResponse:
    html = _POOL_UI_PATH.read_text(encoding="utf-8")
    return HTMLResponse(
        html,
        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


@admin_router.post("/accounts/import", status_code=201)
async def admin_import_edit_account(
    body: AdminAccountImport,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    """Import a dedicated Muse account into local accounts.json (pool='dedicated') + edit_v1.db."""
    try:
        cookies, cookie_expires = _parse_import_cookies(body.cookies)
        missing = missing_session_cookies(cookies)
        if missing:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                f"Missing required session cookie(s): {', '.join(missing)}.",
            )
        acc_kwargs: dict[str, Any] = {
            "label": body.label.strip(),
            "cookies": cookies,
            "cookie_expires": cookie_expires,
            "enabled": True,
            "proxy_id": body.proxy_id.strip(),
            "pool": "dedicated",
        }
        if body.account_ref and body.account_ref.strip():
            acc_kwargs["id"] = body.account_ref.strip()
        acc = Account(**acc_kwargs)
        await svc.pool.upsert(acc)
        row = _edit_service(svc).store.register_account(
            acc.id,
            label=acc.label,
            proxy_id=acc.proxy_id,
            lifecycle_state=LifecycleState.AVAILABLE,
            health_state=HealthState.OK,
            clean_verified=True,
        )
        return JSONResponse(
            {
                "account": {
                    "account_ref": row["account_ref"],
                    "label": row["label"],
                    "lifecycle_state": row["lifecycle_state"],
                    "health_state": row["health_state"],
                    "clean_verified": row["clean_verified_at"] is not None,
                    "proxy_id": row["proxy_id"],
                }
            },
            status_code=201,
        )
    except EditV1Error as exc:
        return _error_response(exc)


@admin_router.post("/accounts/{account_ref}/reset-clean")
async def admin_reset_clean_edit_account(
    account_ref: str,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    """Run QUARANTINED -> CLEANING -> Reset Muse & Verify Clean -> VERIFIED_CLEAN -> AVAILABLE."""
    try:
        res = await _edit_service(svc).reset_and_verify_clean_account(account_ref)
        return JSONResponse(res, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc)


@admin_router.get("/accounts")
async def admin_list_edit_accounts(
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    return _edit_service(svc).admin_inventory()


@admin_router.post("/accounts", status_code=201)
async def admin_register_edit_account(
    body: AdminAccountRegister,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        acc = _edit_service(svc).store.register_account(
            body.account_ref,
            label=body.label,
            lifecycle_state=body.lifecycle_state,
            health_state=body.health_state,
            quota=body.quota,
        )
        return JSONResponse({"account": acc}, status_code=201)
    except EditV1Error as exc:
        return _error_response(exc)


@admin_router.patch("/accounts/{account_ref}/health")
async def admin_set_account_health(
    account_ref: str,
    body: AdminHealthUpdate,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        acc = _edit_service(svc).store.set_account_health(
            account_ref,
            body.health_state,
            last_error=body.reason or None,
        )
        return JSONResponse({"account": acc}, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc)


@admin_router.post("/accounts/{account_ref}/cleanup")
async def admin_transition_cleanup(
    account_ref: str,
    body: AdminCleanupTransition,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    try:
        acc = _edit_service(svc).store.transition_cleanup(
            account_ref,
            body.target,
            clean_proof=body.clean_proof,
            error_message=body.error_message,
        )
        return JSONResponse({"account": acc}, status_code=200)
    except EditV1Error as exc:
        return _error_response(exc)


@admin_router.get("/audit-logs")
async def admin_get_audit_logs(
    svc: Annotated[Services, Depends(get_services)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    account_ref: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    logs = _edit_service(svc).admin_audit_logs(limit=limit, account_ref=account_ref)
    return {"data": logs, "count": len(logs)}


@admin_router.post("/reaper")
async def admin_run_reaper(
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    return {"reaper": _edit_service(svc).reaper_tick()}

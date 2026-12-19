"""Admin-only sample video pool management (/admin/sample-videos)."""

from __future__ import annotations

import asyncio
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import UploadFile

from ...core.media_refs import reference_byte_limit
from ...errors import InvalidRequest, NotFound
from ...services.container import Services
from ...services.uploads import ADMIN_SAMPLE_SCOPE, UploadStoreUnavailable
from ..deps import get_services, require_admin_key

router = APIRouter(
    prefix="/admin/sample-videos",
    tags=["admin"],
    dependencies=[Depends(require_admin_key)],
)
_NO_CACHE = {"Cache-Control": "private, no-store"}
_ALLOWED_FORM_FIELDS = {"file", "template_key", "ttl_seconds"}
_TEMPLATE_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$", re.ASCII)
_MIN_SAMPLE_TTL = 60
_MAX_SAMPLE_TTL = 365 * 86400


class AdminSampleMetadata(BaseModel):
    id: str
    object: Literal["file"] = "file"
    kind: Literal["video"] = "video"
    mime: str
    size: int
    sha256: str
    width: int | None
    height: int | None
    duration: float | None
    audio: bool | None
    created_at: int
    expires_at: int
    version: int = 1
    status: Literal["ready", "processing", "failed", "revoked"] = "ready"
    pool: Literal["admin_sample"] = "admin_sample"
    template_key: str | None = None
    revoked_at: float | None = None


@router.post("", status_code=201, response_model=AdminSampleMetadata)
async def upload_sample_video(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    """Upload an immutable admin-managed sample video (multipart/form-data only)."""
    if request.headers.get("content-type", "").split(";", 1)[0].lower().strip() != "multipart/form-data":
        raise InvalidRequest(
            "Dùng multipart/form-data với trường file (và tùy chọn template_key, ttl_seconds).",
            code="file_requires_multipart",
        )
    try:
        await asyncio.wait_for(svc.uploads.slots.acquire(), 5)
    except asyncio.TimeoutError:
        raise UploadStoreUnavailable("Kho tệp đang bận. Thử lại sau.", code="file_store_busy") from None
    try:
        async with request.form(max_files=1, max_fields=2, max_part_size=256) as form:
            keys = set(form.keys())
            if not keys.issubset(_ALLOWED_FORM_FIELDS):
                raise InvalidRequest("Trường upload mẫu không hợp lệ.", code="invalid_upload")
            file = form.get("file")
            if not isinstance(file, UploadFile):
                raise InvalidRequest("Cần cung cấp đúng một tệp video trong trường file.", code="invalid_upload")
            raw_template = form.get("template_key")
            template_key: str | None = None
            if raw_template is not None:
                if not isinstance(raw_template, str):
                    raise InvalidRequest("template_key không hợp lệ.", code="invalid_upload")
                cleaned = raw_template.strip()
                if cleaned:
                    if not _TEMPLATE_KEY_RE.fullmatch(cleaned):
                        raise InvalidRequest("template_key chỉ chấp nhận ký tự A-Z, a-z, 0-9, ., _, :, - (tối đa 128).",
                                             code="invalid_upload")
                    template_key = cleaned
            raw_ttl = form.get("ttl_seconds")
            ttl_seconds = svc.settings.sample_video_ttl_seconds
            if raw_ttl is not None:
                if not isinstance(raw_ttl, str):
                    raise InvalidRequest("ttl_seconds phải là số nguyên.", code="invalid_upload")
                cleaned_ttl = raw_ttl.strip()
                if cleaned_ttl:
                    try:
                        ttl_seconds = int(cleaned_ttl)
                    except ValueError:
                        raise InvalidRequest("ttl_seconds phải là số nguyên.", code="invalid_upload") from None
                    if not _MIN_SAMPLE_TTL <= ttl_seconds <= _MAX_SAMPLE_TTL:
                        raise InvalidRequest(
                            f"ttl_seconds phải trong khoảng {_MIN_SAMPLE_TTL}..{_MAX_SAMPLE_TTL}.",
                            code="invalid_upload",
                        )
            limit = reference_byte_limit("video")
            if file.size is not None and not 0 < file.size <= limit:
                raise InvalidRequest("Tệp trống hoặc vượt giới hạn dung lượng.", code="reference_limit")
            data = await file.read(limit + 1)
            if not 0 < len(data) <= limit:
                raise InvalidRequest("Tệp trống hoặc vượt giới hạn dung lượng.", code="reference_limit")
            meta = await svc.uploads.create_sample(
                data,
                file.filename or "sample.mp4",
                template_key=template_key,
                ttl_seconds=ttl_seconds,
                declared=file.content_type or "",
            )
    finally:
        svc.uploads.slots.release()
    return JSONResponse(meta.admin_public(), status_code=201, headers=_NO_CACHE)


@router.get("")
async def list_sample_videos(
    svc: Annotated[Services, Depends(get_services)],
    template_key: str | None = None,
) -> dict[str, Any]:
    """List admin-managed sample videos, optionally filtered by template_key."""
    items = await svc.uploads.list_samples(template_key=template_key)
    return {"object": "list", "data": [m.admin_public() for m in items]}


@router.get("/{file_id}", response_model=AdminSampleMetadata)
async def get_sample_video(
    file_id: str,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    meta = await svc.uploads.stat_sample(file_id)
    return JSONResponse(meta.admin_public(), headers=_NO_CACHE)


@router.post("/{file_id}/revoke")
async def revoke_sample_video(
    file_id: str,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    meta = await svc.uploads.revoke(ADMIN_SAMPLE_SCOPE, file_id, pool="admin_sample")
    if meta is None:
        raise NotFound("Không tìm thấy tệp.", code="file_not_found")
    return JSONResponse(
        {
            "id": file_id,
            "object": "file",
            "status": "revoked",
            "revoked": True,
            "pool": "admin_sample",
            "version": meta.version,
            "template_key": meta.template_key,
            "revoked_at": meta.revoked_at,
        },
        headers=_NO_CACHE,
    )


@router.delete("/{file_id}")
async def delete_sample_video(
    file_id: str,
    svc: Annotated[Services, Depends(get_services)],
) -> JSONResponse:
    await svc.uploads.delete_sample(file_id)
    return JSONResponse({"id": file_id, "object": "file", "deleted": True}, headers=_NO_CACHE)

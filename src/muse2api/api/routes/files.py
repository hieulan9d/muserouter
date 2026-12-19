from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import UploadFile

from ...core.media_refs import reference_byte_limit
from ...errors import InvalidRequest, NotFound
from ...services.container import Services
from ...services.uploads import UploadStoreUnavailable
from ..deps import credential_scope, get_services, require_api_key

router = APIRouter(tags=["files"], dependencies=[Depends(require_api_key)])
_NO_CACHE = {"Cache-Control": "private, no-store"}


class FileMetadata(BaseModel):
    id: str
    object: Literal["file"] = "file"
    kind: Literal["image", "video", "audio"]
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


class FileDeleted(BaseModel):
    id: str
    object: Literal["file"] = "file"
    deleted: Literal[True]


class FileRevoked(BaseModel):
    id: str
    object: Literal["file"] = "file"
    status: Literal["revoked"] = "revoked"
    revoked: Literal[True] = True


@router.post("/v1/files", status_code=201, response_model=FileMetadata, openapi_extra={"requestBody": {
    "required": True,
    "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["kind", "file"], "additionalProperties": False,
        "properties": {"kind": {"type": "string", "enum": ["image", "video", "audio"]},
                       "file": {"type": "string", "format": "binary"}},
    }}},
}})
async def upload(request: Request, svc: Annotated[Services, Depends(get_services)]) -> JSONResponse:
    """Upload a verified reusable reference for this key, not a media generation job."""
    if request.headers.get("content-type", "").split(";", 1)[0].lower().strip() != "multipart/form-data":
        raise InvalidRequest("Dùng multipart/form-data với hai trường kind và file.", code="file_requires_multipart")
    try:
        await asyncio.wait_for(svc.uploads.slots.acquire(), 5)
    except asyncio.TimeoutError:
        raise UploadStoreUnavailable("Kho tệp đang bận. Thử lại sau.", code="file_store_busy") from None
    try:
        async with request.form(max_files=1, max_fields=1, max_part_size=64) as form:
            file, kind = form.get("file"), form.get("kind")
            if not isinstance(file, UploadFile) or not isinstance(kind, str) or len(form) != 2:
                raise InvalidRequest("Cần cung cấp đúng một tệp và một loại tệp.", code="invalid_upload")
            limit = reference_byte_limit(kind)
            if file.size is not None and not 0 < file.size <= limit:
                raise InvalidRequest("Tệp trống hoặc vượt giới hạn dung lượng.", code="reference_limit")
            data = await file.read(limit + 1)
            if not 0 < len(data) <= limit:
                raise InvalidRequest("Tệp trống hoặc vượt giới hạn dung lượng.", code="reference_limit")
            meta = await svc.uploads.create(credential_scope(request), kind, data, file.content_type or "")
    finally:
        svc.uploads.slots.release()
    return JSONResponse(meta.public(), status_code=201, headers=_NO_CACHE)


@router.get("/v1/files/{file_id}", response_model=FileMetadata)
async def get_file(file_id: str, request: Request, svc: Annotated[Services, Depends(get_services)]) -> JSONResponse:
    """Get metadata only. File bytes can only be reused with the uploading key."""
    meta = await svc.uploads.stat(credential_scope(request), file_id)
    return JSONResponse(meta.public(), headers=_NO_CACHE)


@router.post("/v1/files/{file_id}/revoke", response_model=FileRevoked)
async def revoke_file(file_id: str, request: Request,
                      svc: Annotated[Services, Depends(get_services)]) -> JSONResponse:
    """Revoke the reusable source for this key; running jobs keep their pinned snapshots."""
    meta = await svc.uploads.revoke(credential_scope(request), file_id, pool="tenant")
    if meta is None:
        raise NotFound("Không tìm thấy tệp.", code="file_not_found")
    return JSONResponse(
        {"id": file_id, "object": "file", "status": "revoked", "revoked": True},
        headers=_NO_CACHE,
    )


@router.delete("/v1/files/{file_id}", response_model=FileDeleted)
async def delete_file(file_id: str, request: Request,
                      svc: Annotated[Services, Depends(get_services)]) -> JSONResponse:
    """Delete the reusable source, not the snapshots held by already admitted jobs."""
    await svc.uploads.delete(credential_scope(request), file_id)
    return JSONResponse({"id": file_id, "object": "file", "deleted": True}, headers=_NO_CACHE)

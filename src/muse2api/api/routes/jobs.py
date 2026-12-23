from __future__ import annotations

import asyncio
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ...core.media_refs import MAX_IMAGE_BYTES, MAX_VIDEO_BYTES
from ...core.models import MEDIA_V2
from ...errors import Conflict, NotFound
from ...services.container import Services
from ...services.media_output import artifact_store, read_verified
from ...services.tasks import TaskStatus
from ..deps import get_services, require_api_key
from ..media_v2 import check_task_scope

router = APIRouter(tags=["jobs"], dependencies=[Depends(require_api_key)])
_MIMES = {"image/png", "image/jpeg", "image/webp", "video/mp4", "video/quicktime", "video/webm"}


@router.get("/v1/jobs/{task_id}/result", response_class=Response, responses={
    200: {"description": "Authenticated media bytes; verify SHA-256 and Content-Length against the job receipt.",
          "headers": {
              "X-Muse-SHA256": {"schema": {"type": "string", "pattern": "^[a-f0-9]{64}$"}},
              "Content-Length": {"schema": {"type": "integer"}, "description": "Number of returned bytes."},
              "X-Muse-Artifact-State": {"schema": {"type": "string", "enum": ["verified", "retained_original"]}},
          },
          "content": {mime: {"schema": {"type": "string", "format": "binary"}}
                      for mime in sorted(_MIMES | {"application/octet-stream"})}},
    401: {"description": "Invalid Router key"}, 404: {"description": "Not found for this key"},
    409: {"description": "Result not ready or held for review"},
})
async def result(task_id: str, request: Request, svc: Annotated[Services, Depends(get_services)],
                 original: bool = False) -> Response:
    """Download a verified V2 result; request original=true to inspect a retained failed result."""
    task = svc.tasks.get_for_api(task_id)
    if task is None or task.request.get("model") not in MEDIA_V2:
        raise NotFound("Task not found.")
    check_task_scope(task, request)
    check = task.execution.get("outputCheck") or {}
    name = check.get("artifact_id")
    if task.status != TaskStatus.SUCCEEDED:
        if not original or task.execution.get("state") != "output_rejected" or not isinstance(name, str):
            raise Conflict("Kết quả chưa sẵn sàng hoặc cần đối soát.", code="result_not_ready")
    if not isinstance(name, str):
        raise NotFound("Không tìm thấy tệp kết quả.", code="result_not_found")
    expires = check.get("expires_at")
    if type(expires) is int and expires <= time.time():
        raise NotFound("Không tìm thấy tệp kết quả.", code="result_not_found")
    # Model/tenant/status checks precede even local IO. A private record never
    # falls back to the historic anonymous media directory on a missing file.
    store = artifact_store(task, svc.media, svc.private_media)
    try:
        data = await asyncio.to_thread(
            read_verified, store, name, check, MAX_VIDEO_BYTES if task.kind == "video" else MAX_IMAGE_BYTES,
        )
    except (OSError, NotFound):
        data = None
    if data is None:
        raise NotFound("Không tìm thấy tệp kết quả.", code="result_not_found")
    verified = task.status == TaskStatus.SUCCEEDED
    mime = check.get("mime") if verified else None
    # Invalid artifacts are download-only, never an inline active document.
    headers = {"Cache-Control": "private, no-store",
               "Vary": "Authorization, X-API-Key",
               "X-Content-Type-Options": "nosniff",
               "X-Muse-SHA256": check["sha256"],
               "X-Muse-Artifact-State": "verified" if verified else "retained_original",
               "Content-Disposition": f'attachment; filename="{name}"'}
    return Response(data, media_type=mime if mime in _MIMES else "application/octet-stream", headers=headers)

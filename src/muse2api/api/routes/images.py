from __future__ import annotations

import asyncio
import hashlib
import base64
import mimetypes
import time
from dataclasses import replace
from typing import Annotated, Any, cast

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError
from starlette.datastructures import FormData, UploadFile

from ...core.image_checks import validate_prompt
from ...core.media import load_image_ref
from ...core.models import resolve_model
from ...drivers.base import ImageRequest, InputImage, ProgressCallback
from ...errors import InvalidRequest, Muse2APIError, NotFound
from ...services.container import Services
from ...services.events import current_job_id
from ...services.tasks import Task, note_media_phase
from ..deps import get_services, public_base, require_api_key, submission_key
from ..schemas import ImageGenerationRequest

router = APIRouter(tags=["images"], dependencies=[Depends(require_api_key)])

# Reference images attached to one muse.ai message.
MAX_REFERENCE_IMAGES = 4

# Asking muse.ai for a "transparent background" makes it reply with text only, so
# ask for an easy-to-cut plain background and remove it locally instead.
_CUTOUT_HINT = "Isolated subject on a plain, uncluttered studio background."


def _task_view(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "object": "image.task",
        "status": task.status.value,
        "progress": task.progress,
        "created_at": int(task.created_at),
        "model": task.request.get("model"),
        "result": task.result,
        "error": task.error,
        **({"execution": {key: task.execution[key] for key in ("state", "attempt", "delayMs", "recovery")
                          if key in task.execution}} if task.execution else {}),
    }


async def _generate(body: ImageGenerationRequest, refs: list[InputImage],
                    request: Request, svc: Services) -> dict[str, Any]:
    spec = resolve_model(body.model, "image")
    validate_prompt(body.prompt, len(refs))
    if any(not ref.data or not ref.mime.startswith("image/") for ref in refs):
        raise InvalidRequest("Ảnh tham chiếu trống hoặc sai định dạng.", code="invalid_reference")
    request.state.model = body.model or spec.id
    if len(refs) > MAX_REFERENCE_IMAGES:
        message = f"Chỉ hỗ trợ tối đa {MAX_REFERENCE_IMAGES} ảnh tham chiếu."
        raise InvalidRequest(message)
    prompt_tokens = max(1, len(body.prompt) // 4)
    completion_tokens = 1000 * max(1, body.n)
    total_tokens = prompt_tokens + completion_tokens
    request.state.prompt_tokens = prompt_tokens
    request.state.completion_tokens = completion_tokens
    request.state.total_tokens = total_tokens
    if body.async_:
        return _submit(body, refs, request, svc, total_tokens=total_tokens)
    svc.pool.require_ready("image")
    meta: dict[str, Any] = {"model": spec.id, "prompt": body.prompt, "size": body.size,
                             "n": body.n, "references": len(refs)}
    task = svc.tasks.start_sync("image", meta)
    request.state.task_id = task.id
    key_name = getattr(request.state, "key_name", None) or "admin"
    svc.events.start_job(
        task.id,
        kind="image",
        model=spec.id,
        prompt=body.prompt[:140],
        key_name=key_name,
    )
    try:
        async with svc.resources.slot("image"):
            with svc.tasks.track_phase(task):
                resp, task_result = await _run_media(body, refs, public_base(request), svc, job_id=task.id)
    except asyncio.CancelledError:
        svc.events.finish_job(task.id, status="failed", error="cancelled")
        await svc.tasks.finish_sync(task, cancelled=True)
        raise
    except Muse2APIError as exc:
        svc.events.finish_job(task.id, status="failed", error=exc.message)
        await svc.tasks.finish_sync(task, error={"message": exc.message, "code": exc.code})
        raise
    except Exception as exc:
        svc.events.finish_job(task.id, status="failed", error=str(exc) or type(exc).__name__)
        await svc.tasks.finish_sync(task, error={"message": str(exc), "code": "internal_error"})
        raise
    first_item = (task_result.get("data") or [{}])[0]
    svc.events.finish_job(
        task.id,
        status="succeeded",
        media_url=first_item.get("url", ""),
        media_mime=first_item.get("mime", "image/png"),
        total_tokens=total_tokens,
    )
    await svc.tasks.finish_sync(task, result=task_result)
    return resp


def _submit(body: ImageGenerationRequest, refs: list[InputImage], request: Request,
            svc: Services, *, total_tokens: int = 0) -> dict[str, Any]:
    """Run the generation as a background task; results are stored as media URLs."""
    spec = resolve_model(body.model, "image")
    body = body.model_copy(update={"response_format": "url", "image": None})
    base = public_base(request)
    key_name = getattr(request.state, "key_name", None) or "admin"
    job_id_holder: list[str] = []

    async def runner(progress: ProgressCallback) -> dict[str, Any]:
        job_id = job_id_holder[0]
        try:
            def on_progress(pct: int) -> None:
                progress(pct)
                svc.events.update_job(job_id, stage="generating", progress=pct)

            resp, task_result = await _run_media(body, refs, base, svc, job_id=job_id, on_progress=on_progress)
        except BaseException as exc:
            svc.events.finish_job(
                job_id,
                status="failed",
                error=str(exc) or type(exc).__name__,
            )
            raise
        progress(100)
        first_item = (task_result.get("data") or [{}])[0]
        svc.events.finish_job(
            job_id,
            status="succeeded",
            media_url=first_item.get("url", ""),
            media_mime=first_item.get("mime", "image/png"),
            total_tokens=total_tokens,
        )
        return resp

    meta: dict[str, Any] = {"model": spec.id, "prompt": body.prompt, "size": body.size,
                             "n": body.n, "references": len(refs)}
    key = submission_key(request)
    if key and (existing := svc.tasks.find_by_key("image", key)):
        request.state.task_id = existing.id
        return _task_view(existing)
    svc.pool.require_ready("image")
    task = svc.tasks.submit("image", meta, runner, idempotency_key=key)
    job_id_holder.append(task.id)
    svc.events.start_job(
        task.id,
        kind="image",
        model=spec.id,
        prompt=body.prompt[:140],
        key_name=key_name,
    )
    request.state.task_id = task.id
    return _task_view(task)


async def _run_media(body: ImageGenerationRequest, refs: list[InputImage], base: str,
                     svc: Services, *, job_id: str | None = None,
                     on_progress: ProgressCallback | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Generate images, save media copies for task history, and return ``(api_response, task_result)``."""
    spec = resolve_model(body.model, "image")
    transparent = body.background == "transparent"
    prompt = f"{body.prompt.rstrip('. ')}. {_CUTOUT_HINT}" if transparent else body.prompt
    req = ImageRequest(prompt=prompt, model=spec.id, size=body.size, n=body.n,
                       reference_images=refs, timeout=svc.settings.image_timeout, on_progress=on_progress)
    tok = current_job_id.set(job_id) if job_id else None
    try:
        results = await svc.gateway.generate_image(req)
    finally:
        if tok is not None:
            current_job_id.reset(tok)
    if transparent:
        # After the gateway call, so the account is not held during matting.
        results = [replace(r, data=await svc.matting.remove(r.data), mime="image/png")
                   for r in results]
    created = int(time.time())
    response_items: list[dict[str, Any]] = []
    task_items: list[dict[str, Any]] = []
    for r in results:
        name = await asyncio.to_thread(svc.media.save, r.data, r.mime, prefix="img")
        note_media_phase(localArtifact={"routerResultId": name, "kind": "image", "mime": r.mime,
                                       "sha256": hashlib.sha256(r.data).hexdigest(), "size": len(r.data)})
        url = f"{base}/v1/media/{name}"
        task_items.append({"revised_prompt": r.revised_prompt, "url": url, "mime": r.mime})
        if body.response_format == "b64_json":
            response_items.append({
                "revised_prompt": r.revised_prompt,
                "b64_json": base64.b64encode(r.data).decode(),
            })
        else:
            response_items.append({"revised_prompt": r.revised_prompt, "url": url})
    return (
        {"created": created, "data": response_items},
        {"created": created, "data": task_items, "count": len(task_items)},
    )


@router.post("/v1/images/generations")
async def generate_images(body: ImageGenerationRequest, request: Request,
                          svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    if isinstance(body.image, list):
        refs = body.image
    elif body.image:
        refs = [body.image]
    else:
        refs = []
    if len(refs) > MAX_REFERENCE_IMAGES:
        raise InvalidRequest(f"Chỉ hỗ trợ tối đa {MAX_REFERENCE_IMAGES} ảnh tham chiếu.")
    validate_prompt(body.prompt, len(refs))
    try:
        loaded = [InputImage(*(await load_image_ref(ref))) for ref in refs]
    except httpx.TransportError as exc:
        raise InvalidRequest("Không kết nối được khi tải ảnh mẫu. Kiểm tra đường dẫn hoặc tải ảnh trực tiếp.",
                             code="reference_connection_failed") from exc
    except (InvalidRequest, httpx.HTTPStatusError) as exc:
        raise InvalidRequest("Không đọc được ảnh tham chiếu. Kiểm tra tệp hoặc đường dẫn.",
                             code="invalid_reference") from exc
    return await _generate(body, loaded, request, svc)


def _parse_edit_form(form: FormData) -> tuple[list[UploadFile], dict[str, str]]:
    """Split an edit multipart form into image files and string fields."""
    if form.get("mask") is not None:
        message = "mask is not supported; muse.ai cannot inpaint a region"
        raise InvalidRequest(message)
    files = [f for key in ("image", "image[]") for f in cast(list[Any], form.getlist(key))
             if isinstance(f, UploadFile)]
    if not files:
        message = "Cần đính kèm ít nhất một ảnh để chỉnh sửa."
        raise InvalidRequest(message, code="missing_reference")
    fields = {
        k: v
        for k, v in form.items()
        if isinstance(v, str) and k not in ("image", "image[]")
    }
    return files, fields


async def _reference_images(files: list[UploadFile]) -> list[InputImage]:
    """Read uploaded files into InputImage references, guessing mime when missing."""
    refs: list[InputImage] = []
    for f in files:
        mime = f.content_type or ""
        if not mime.startswith("image/"):
            mime = mimetypes.guess_type(f.filename or "")[0] or "image/png"
        refs.append(InputImage(data=await f.read(), mime=mime))
    return refs


@router.post("/v1/images/edits")
async def edit_images(request: Request, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """OpenAI-style multipart edit: ``image`` / ``image[]`` files plus a prompt.

    muse.ai has no inpainting, so the images act as references for a new image
    and ``mask`` is rejected rather than silently ignored.
    """
    form = await request.form()
    files, fields = _parse_edit_form(form)
    try:
        body = ImageGenerationRequest(**cast(Any, fields))
    except ValidationError as exc:
        if exc.errors()[0]["loc"] == ("prompt",):
            raise InvalidRequest("Cần nhập mô tả chỉnh sửa ảnh.", code="incomplete_prompt") from exc
        raise InvalidRequest(exc.errors()[0].get("msg", "invalid request")) from exc
    if len(files) > MAX_REFERENCE_IMAGES:
        raise InvalidRequest(f"Chỉ hỗ trợ tối đa {MAX_REFERENCE_IMAGES} ảnh tham chiếu.")
    refs = await _reference_images(files)
    return await _generate(body, refs, request, svc)


@router.get("/v1/images/generations/{task_id}")
async def get_image_task(task_id: str, request: Request,
                         svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    task = svc.tasks.get(task_id)
    if task is None or task.kind != "image":
        message = f"image task '{task_id}' not found"
        raise NotFound(message)
    request.state.model = task.request.get("model")
    return _task_view(task)


@router.get("/v1/images/generations/by-key/current")
async def lookup_image_submission(
    request: Request, svc: Annotated[Services, Depends(get_services)]
) -> dict[str, Any]:
    """Read only. A missing scoped key is not proof the provider never accepted it."""
    task = svc.tasks.find_by_key("image", submission_key(request))
    if task is None or task.kind != "image":
        raise NotFound("submission not found")
    request.state.model = task.request.get("model")
    return _task_view(task)

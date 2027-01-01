from __future__ import annotations

import asyncio
import base64
import hashlib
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
from ...core.models import GEMINI_IMAGE, GEMINI_MAX_REFERENCES, IMAGE_V2, resolve_model
from ...drivers.base import ImageRequest, InputImage, ProgressCallback
from ...errors import Conflict, InvalidRequest, Muse2APIError, NotFound
from ...services.container import Services
from ...services.events import current_job_id
from ...services.tasks import Task, note_media_phase
from ..deps import get_services, model_gateway, public_base, require_api_key, submission_key
from ..media_inputs import chat_prompt, chat_references, check_legacy, edit_sources, ratio
from ..media_v2 import V2_PARAMETERS, check_task_scope, submit_v2
from ..media_v2 import task_view as _task_view
from ..schemas import ImageGenerationRequest

router = APIRouter(tags=["images"], dependencies=[Depends(require_api_key)])

# Reference images attached to one muse.ai message.
MAX_REFERENCE_IMAGES = 4

# Asking muse.ai for a "transparent background" makes it reply with text only, so
# ask for an easy-to-cut plain background and remove it locally instead.
_CUTOUT_HINT = "Isolated subject on a plain, uncluttered studio background."


def _check_images(refs: list[InputImage]) -> None:
    if any(not ref.data or not ref.mime.startswith("image/") for ref in refs):
        raise InvalidRequest("Ảnh tham chiếu trống hoặc sai định dạng.", code="invalid_reference")


async def _generate(body: ImageGenerationRequest, refs: list[InputImage],
                    request: Request, svc: Services) -> dict[str, Any]:
    spec = resolve_model(body.model, "image")
    validate_prompt(body.prompt, len(refs))
    _check_images(refs)
    request.state.model = body.model or spec.id
    if len(refs) > 10:
        message = "Chỉ hỗ trợ tối đa 10 ảnh tham chiếu."
        raise InvalidRequest(message)
    prompt_tokens = max(1, len(body.prompt) // 4)
    completion_tokens = 1000 * max(1, body.n)
    total_tokens = prompt_tokens + completion_tokens
    request.state.prompt_tokens = prompt_tokens
    request.state.completion_tokens = completion_tokens
    request.state.total_tokens = total_tokens
    if not body.async_ and (key := submission_key(request)):
        svc.tasks.guard_legacy_sync("image", key)
    if body.async_:
        return _submit(body, refs, request, svc, total_tokens=total_tokens)
    if spec.id != GEMINI_IMAGE:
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
        await svc.tasks.finish_sync(task, error={
            k: v for k, v in exc.to_body()["error"].items() if k != "type"})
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


def _existing(svc: Services, key: str | None, model: str) -> Task | None:
    task = svc.tasks.find_persisted_by_key("image", key)
    if task and (used := task.request.get("model")) != model and {used, model} & {IMAGE_V2, GEMINI_IMAGE}:
        raise Conflict("Key already used with another model.", code="idempotency_conflict")
    return task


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
    if existing := _existing(svc, key, spec.id):
        request.state.task_id = existing.id
        return _task_view(existing)
    if spec.id != GEMINI_IMAGE:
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
        gateway = svc.gemini.gateway if spec.id == GEMINI_IMAGE and svc.gemini else svc.gateway
        results = await gateway.generate_image(req)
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
        # Gemini may answer in another ratio than the one asked for; the size tells.
        extra = {"width": r.width, "height": r.height} if spec.id == GEMINI_IMAGE else {}
        task_items.append({"revised_prompt": r.revised_prompt, "url": url, "mime": r.mime, **extra})
        if body.response_format == "b64_json":
            response_items.append({
                "revised_prompt": r.revised_prompt,
                "b64_json": base64.b64encode(r.data).decode(), **extra,
            })
        else:
            response_items.append({"revised_prompt": r.revised_prompt, "url": url, **extra})
    return (
        {"created": created, "data": response_items},
        {"created": created, "data": task_items, "count": len(task_items)},
    )


@router.post("/v1/images/generations", openapi_extra={"parameters": V2_PARAMETERS})
async def generate_images(body: ImageGenerationRequest, request: Request,
                          svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    model = resolve_model(body.model, "image").id
    if model == IMAGE_V2:
        return await submit_v2(body, request, svc)
    if model == GEMINI_IMAGE:
        return await _gemini(body, request, svc)
    body, refs = await _load_references(body, request, svc, MAX_REFERENCE_IMAGES)
    return await _generate(body, refs, request, svc)


async def _gemini(body: ImageGenerationRequest, request: Request, svc: Services,
                  files: list[UploadFile] | None = None) -> dict[str, Any]:
    """Refuse what Gemini cannot do, and say so when nothing was created."""
    key = submission_key(request)
    try:
        model_gateway(request, svc, GEMINI_IMAGE)
        # Before any other check: a repeated request gets its job, whatever changed since.
        if body.async_ and (existing := _existing(svc, key, GEMINI_IMAGE)):
            request.state.task_id = existing.id
            request.state.model = GEMINI_IMAGE
            return _task_view(existing)
        if body.n != 1:
            raise InvalidRequest("Gemini makes one image per request; use n=1.", code="unsupported_batch")
        count = len(files or body.reference_images) or (
            len(body.image) if isinstance(body.image, list) else int(body.image is not None))
        if count > GEMINI_MAX_REFERENCES:
            raise InvalidRequest(f"Gemini takes at most {GEMINI_MAX_REFERENCES} reference images.",
                                 code="reference_limit")
        body = body.model_copy(update={"size": ratio(body), "aspect_ratio": None})
        validate_prompt(body.prompt, count)
        if svc.gemini and (error := svc.gemini.image_error()):
            raise error
        if files:
            check_legacy(body)
            refs = await _reference_images(files)
        else:
            body, refs = await _load_references(body, request, svc, GEMINI_MAX_REFERENCES)
        _check_images(refs)
    except Muse2APIError as exc:
        if not (key and svc.tasks.find_persisted_by_key("image", key)):
            exc.acceptance = "not_created"
        raise
    return await _generate(body, refs, request, svc)


async def _load_references(body: ImageGenerationRequest, request: Request, svc: Services,
                           limit: int) -> tuple[ImageGenerationRequest, list[InputImage]]:
    if body.aspect_ratio:
        body = body.model_copy(update={"size": ratio(body)})
    if body.reference_images:
        refs_typed = await chat_references(body, request, svc)
        body = body.model_copy(update={"prompt": chat_prompt(body.prompt, refs_typed), "reference_images": []})
        return body, [InputImage(r.data, r.mime) for r in refs_typed]
    check_legacy(body)
    if isinstance(body.image, list):
        refs = body.image
    elif body.image:
        refs = [body.image]
    else:
        refs = []
    if len(refs) > limit:
        raise InvalidRequest(f"Chỉ hỗ trợ tối đa {limit} ảnh tham chiếu.")
    validate_prompt(body.prompt, len(refs))
    try:
        loaded = [InputImage(*(await load_image_ref(ref))) for ref in refs]
    except httpx.TransportError as exc:
        raise InvalidRequest("Không kết nối được khi tải ảnh mẫu. Kiểm tra đường dẫn hoặc tải ảnh trực tiếp.",
                             code="reference_connection_failed") from exc
    except (InvalidRequest, httpx.HTTPStatusError) as exc:
        if isinstance(exc, InvalidRequest) and exc.code == "reference_connection_failed":
            raise
        raise InvalidRequest("Không đọc được ảnh tham chiếu. Kiểm tra tệp hoặc đường dẫn.",
                             code="invalid_reference") from exc
    return body, loaded


def _parse_edit_form(form: FormData) -> tuple[list[UploadFile], dict[str, str]]:
    """Split an edit multipart form into image files and string fields."""
    if any(len(form.getlist(key)) > 1 for key in ("model", "n", "size", "aspect_ratio", "prompt", "async")):
        raise InvalidRequest("Repeated multipart control field.", code="invalid_request")
    if form.get("mask") is not None:
        message = "mask is not supported; muse.ai cannot inpaint a region"
        raise InvalidRequest(message)
    allowed = {"image", "image[]"}
    v2 = form.get("model") == IMAGE_V2
    if v2:
        allowed.update({"reference_images", "reference_images[]"})
    files = [f for key, f in form.multi_items() if key in allowed and isinstance(f, UploadFile)]
    if any(isinstance(value, UploadFile) and key not in allowed for key, value in form.multi_items()):
        raise InvalidRequest("Unknown multipart file field.", code="invalid_reference")
    if not files:
        message = "Cần đính kèm ít nhất một ảnh để chỉnh sửa."
        raise InvalidRequest(message, code="missing_reference")
    fields = {
        k: v
        for k, v in form.items()
        if isinstance(v, str) and k not in allowed and not (v2 and k in {"role", "name"})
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


@router.post("/v1/images/edits", openapi_extra={"parameters": V2_PARAMETERS, "requestBody": {
    "required": True, "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["prompt"],
        "properties": {
            "model": {"type": "string", "description": "muse-image or muse-image-2.0"},
            "prompt": {"type": "string", "minLength": 1},
            "async": {"type": "boolean", "default": False}, "size": {"type": "string"},
            "aspect_ratio": {"type": "string", "description": "V2 alias for size; both must match."},
            "n": {"type": "integer", "minimum": 1, "maximum": 4, "default": 1,
                  "description": "V2 accepts n=1 only."},
            "response_format": {"type": "string", "enum": ["url", "b64_json"]},
            "image": {"type": "array", "items": {"type": "string", "format": "binary"},
                      "description": "Repeat image/image[] in upload order (1–4 legacy, 1–10 V2)."},
            "image[]": {"type": "array", "items": {"type": "string", "format": "binary"}},
            "reference_images[]": {"type": "array", "items": {"type": "string", "format": "binary"},
                                   "description": "Alternative file field for V2 only."},
            "role": {"type": "array", "items": {"type": "string"},
                     "description": "V2: omit or repeat exactly once per file in upload order."},
            "name": {"type": "array", "items": {"type": "string"},
                     "description": "V2: omit or repeat exactly once per file, names unique case-insensitively."},
        },
    }}},
}})
async def edit_images(request: Request, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """OpenAI-style multipart edit: ``image`` / ``image[]`` files plus a prompt.

    muse.ai has no inpainting, so the images act as references for a new image
    and ``mask`` is rejected rather than silently ignored.
    """
    async with request.form(max_files=20) as form:
        return await _edit_form(form, request, svc)


async def _edit_form(form: FormData, request: Request, svc: Services) -> dict[str, Any]:
    files, fields = _parse_edit_form(form)
    try:
        body = ImageGenerationRequest(**cast(Any, fields))
    except ValidationError as exc:
        if exc.errors()[0]["loc"] == ("prompt",):
            raise InvalidRequest("Cần nhập mô tả chỉnh sửa ảnh.", code="incomplete_prompt") from exc
        raise InvalidRequest(exc.errors()[0].get("msg", "invalid request")) from exc
    model = resolve_model(body.model, "image").id
    if model == IMAGE_V2:
        return await submit_v2(body, request, svc, await edit_sources(form, files))
    if model == GEMINI_IMAGE:
        return await _gemini(body, request, svc, files)
    check_legacy(body)
    if len(files) > MAX_REFERENCE_IMAGES:
        raise InvalidRequest(f"Chỉ hỗ trợ tối đa {MAX_REFERENCE_IMAGES} ảnh tham chiếu.")
    refs = await _reference_images(files)
    return await _generate(body, refs, request, svc)


@router.get("/v1/images/generations/{task_id}")
async def get_image_task(task_id: str, request: Request,
                         svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    task = svc.tasks.get_for_api(task_id)
    message = f"image task '{task_id}' not found"
    if task is None or task.kind != "image":
        raise NotFound(message)
    check_task_scope(task, request, message)
    request.state.model = task.request.get("model")
    return _task_view(task)


@router.get("/v1/images/generations/by-key/current")
async def lookup_image_submission(
    request: Request, svc: Annotated[Services, Depends(get_services)]
) -> dict[str, Any]:
    """Read only. A missing scoped key is not proof the provider never accepted it."""
    task = svc.tasks.find_persisted_by_key("image", submission_key(request))
    if task is None or task.kind != "image":
        raise NotFound("submission not found")
    check_task_scope(task, request, "submission not found")
    request.state.model = task.request.get("model")
    return _task_view(task)

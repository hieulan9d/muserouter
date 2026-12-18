from __future__ import annotations

import asyncio
import hashlib
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from ...core.media import load_image_ref
from ...core.media_refs import inspect_video
from ...core.video_duration import VideoDurationError, resolve_video_duration
from ...core.models import VIDEO_V2, resolve_model
from ...drivers.base import InputImage, ProgressCallback, VideoRequest
from ...errors import Conflict, InvalidRequest, NotFound
from ...services.container import Services
from ...services.events import current_job_id
from ...services.tasks import note_media_phase
from ..deps import get_services, public_base, require_api_key, submission_key
from ..media_inputs import chat_prompt, chat_references, check_legacy, ratio
from ..media_v2 import V2_DURATION_ERROR_DOC, V2_PARAMETERS, VIDEO_JOB_DOC, check_task_scope, submit_v2
from ..media_v2 import task_view as _task_view
from ..schemas import VideoCreateRequest

router = APIRouter(tags=["videos"], dependencies=[Depends(require_api_key)])


async def _prompt_output(prompt: str, data: bytes) -> dict[str, Any]:
    """Report chat output independently of model identity. Never replay a mismatch."""
    try:
        requested = resolve_video_duration(prompt).seconds
    except VideoDurationError:
        # The legacy endpoint also accepts lengths outside the V2 contract.
        return {}
    if requested is None:
        return {}
    try:
        actual = (await inspect_video(data))["duration"]
    except InvalidRequest:
        actual = None
    return {"requested_duration": requested, "actual_duration": actual,
            "duration_match": None if actual is None else abs(actual - requested) <= 0.25}


@router.post("/v1/videos", openapi_extra={"parameters": V2_PARAMETERS},
             responses={200: VIDEO_JOB_DOC, 422: V2_DURATION_ERROR_DOC})
async def create_video(body: VideoCreateRequest, request: Request,
                       svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    spec = resolve_model(body.model, "video")
    if spec.id == VIDEO_V2:
        return await submit_v2(body, request, svc)
    refs = []
    if body.reference_images or body.reference_videos or body.reference_audios or body.previous_video:
        if body.previous_video:
            raise InvalidRequest("Use reference_videos for default chat. Continuation requires V2.",
                                 code="unsupported_reference")
        resolve_video_duration(body.prompt, body.duration, body.seconds, chat=True)
        refs = await chat_references(body, request, svc)
    else:
        check_legacy(body)
    request.state.model = body.model or spec.id
    frame_ref = None if refs else body.image or body.input_reference
    first_frame = InputImage(*(await load_image_ref(frame_ref))) if frame_ref else None
    body = body.model_copy(update={"image": None, "input_reference": None, "reference_images": [],
                                  "reference_videos": [], "reference_audios": [],
                                  "size": ratio(body) if body.aspect_ratio else body.size})
    base = public_base(request)
    duration = body.duration or body.seconds or 5
    prompt_tokens = max(1, len(body.prompt) // 4)
    completion_tokens = 2500 * max(1, int(duration))
    total_tokens = prompt_tokens + completion_tokens
    request.state.prompt_tokens = prompt_tokens
    request.state.completion_tokens = completion_tokens
    request.state.total_tokens = total_tokens
    key_name = getattr(request.state, "key_name", None) or "admin"
    job_id_holder: list[str] = []

    async def runner(progress: ProgressCallback) -> dict[str, Any]:
        job_id = job_id_holder[0]

        def on_prog(pct: int) -> None:
            progress(pct)
            svc.events.update_job(job_id, stage="generating", progress=pct)

        req = VideoRequest(prompt=chat_prompt(body.prompt, refs), model=spec.id, size=body.size, references=refs,
                           duration=body.duration or body.seconds, first_frame=first_frame,
                           timeout=svc.settings.video_timeout, on_progress=on_prog)
        tok = current_job_id.set(job_id)
        try:
            result = await svc.gateway.generate_video(req)
            name = await asyncio.to_thread(svc.media.save, result.data, result.mime, prefix="vid")
            note_media_phase(localArtifact={"routerResultId": name, "kind": "video", "mime": result.mime,
                                           "sha256": hashlib.sha256(result.data).hexdigest(), "size": len(result.data)})
            media_url = f"{base}/v1/media/{name}"
            timing = await _prompt_output(body.prompt, result.data) if req.duration is None else {}
            svc.events.finish_job(
                job_id,
                status="succeeded",
                media_url=media_url,
                media_mime=result.mime,
                total_tokens=total_tokens,
            )
            return {"url": media_url, "mime": result.mime,
                    "width": result.width, "height": result.height, **timing}
        except BaseException as exc:
            svc.events.finish_job(
                job_id,
                status="failed",
                error=str(exc) or type(exc).__name__,
            )
            raise
        finally:
            current_job_id.reset(tok)

    request_meta: dict[str, Any] = {
        "model": spec.id, "prompt": body.prompt, "size": body.size, "duration": body.duration or body.seconds,
        "has_first_frame": bool(first_frame or (refs and refs[0].role == "first_frame")),
        "references": len(refs) + int(first_frame is not None),
    }
    key = submission_key(request)
    if key and (existing := svc.tasks.find_persisted_by_key("video", key)):
        if existing.request.get("model") == VIDEO_V2:
            raise Conflict("Key already used with another model.", code="idempotency_conflict")
        request.state.task_id = existing.id
        return _task_view(existing)
    svc.pool.require_ready("video")
    task = svc.tasks.submit("video", request_meta, runner, idempotency_key=key)
    job_id_holder.append(task.id)
    svc.events.start_job(
        task.id,
        kind="video",
        model=spec.id,
        prompt=body.prompt[:140],
        key_name=key_name,
    )
    request.state.task_id = task.id
    return _task_view(task)


@router.get("/v1/videos/{task_id}", responses={200: VIDEO_JOB_DOC})
async def get_video(task_id: str, request: Request,
                    svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    task = svc.tasks.get_for_api(task_id)
    message = f"video task '{task_id}' not found"
    if task is None or task.kind != "video":
        raise NotFound(message)
    check_task_scope(task, request, message)
    request.state.model = task.request.get("model")
    return _task_view(task)


@router.get("/v1/videos/by-key/current", responses={200: VIDEO_JOB_DOC})
async def lookup_video_submission(
    request: Request, svc: Annotated[Services, Depends(get_services)]
) -> dict[str, Any]:
    """Read only. A missing scoped key is not proof the provider never accepted it."""
    task = svc.tasks.find_persisted_by_key("video", submission_key(request))
    if task is None or task.kind != "video":
        raise NotFound("submission not found")
    check_task_scope(task, request, "submission not found")
    request.state.model = task.request.get("model")
    return _task_view(task)

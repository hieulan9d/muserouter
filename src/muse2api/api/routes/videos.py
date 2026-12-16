from __future__ import annotations

import asyncio
import hashlib
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from ...core.media import load_image_ref
from ...core.models import resolve_model
from ...drivers.base import InputImage, ProgressCallback, VideoRequest
from ...errors import NotFound
from ...services.container import Services
from ...services.events import current_job_id
from ...services.tasks import Task, note_media_phase
from ..deps import get_services, public_base, require_api_key, submission_key
from ..schemas import VideoCreateRequest

router = APIRouter(tags=["videos"], dependencies=[Depends(require_api_key)])


def _task_view(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "object": "video",
        "status": task.status.value,
        "progress": task.progress,
        "created_at": int(task.created_at),
        "model": task.request.get("model"),
        "result": task.result,
        "error": task.error,
        **({"execution": {key: task.execution[key] for key in ("state", "attempt", "delayMs", "recovery")
                          if key in task.execution}} if task.execution else {}),
    }


@router.post("/v1/videos")
async def create_video(body: VideoCreateRequest, request: Request,
                       svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    request.state.model = body.model  # logged even if it does not resolve
    spec = resolve_model(body.model, "video")
    request.state.model = body.model or spec.id
    frame_ref = body.image or body.input_reference
    first_frame = InputImage(*(await load_image_ref(frame_ref))) if frame_ref else None
    body = body.model_copy(update={"image": None, "input_reference": None})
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

        req = VideoRequest(prompt=body.prompt, model=spec.id, size=body.size,
                           duration=body.duration or body.seconds, first_frame=first_frame,
                           timeout=svc.settings.video_timeout, on_progress=on_prog)
        tok = current_job_id.set(job_id)
        try:
            result = await svc.gateway.generate_video(req)
            name = await asyncio.to_thread(svc.media.save, result.data, result.mime, prefix="vid")
            note_media_phase(localArtifact={"routerResultId": name, "kind": "video", "mime": result.mime,
                                           "sha256": hashlib.sha256(result.data).hexdigest(), "size": len(result.data)})
            media_url = f"{base}/v1/media/{name}"
            svc.events.finish_job(
                job_id,
                status="succeeded",
                media_url=media_url,
                media_mime=result.mime,
                total_tokens=total_tokens,
            )
            return {"url": media_url, "mime": result.mime,
                    "width": result.width, "height": result.height}
        except BaseException as exc:
            svc.events.finish_job(
                job_id,
                status="failed",
                error=str(exc) or type(exc).__name__,
            )
            raise
        finally:
            current_job_id.reset(tok)

    request_meta: dict[str, Any] = {"model": spec.id, "prompt": body.prompt, "size": body.size,
                    "duration": body.duration or body.seconds, "has_first_frame": bool(first_frame)}
    key = submission_key(request)
    if key and (existing := svc.tasks.find_by_key("video", key)):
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


@router.get("/v1/videos/{task_id}")
async def get_video(task_id: str, request: Request,
                    svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    task = svc.tasks.get(task_id)
    if task is None or task.kind != "video":
        message = f"video task '{task_id}' not found"
        raise NotFound(message)
    request.state.model = task.request.get("model")
    return _task_view(task)


@router.get("/v1/videos/by-key/current")
async def lookup_video_submission(
    request: Request, svc: Annotated[Services, Depends(get_services)]
) -> dict[str, Any]:
    """Read only. A missing scoped key is not proof the provider never accepted it."""
    task = svc.tasks.find_by_key("video", submission_key(request))
    if task is None or task.kind != "video":
        raise NotFound("submission not found")
    request.state.model = task.request.get("model")
    return _task_view(task)

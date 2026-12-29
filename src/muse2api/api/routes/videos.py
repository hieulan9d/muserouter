from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from ...core.media import load_image_ref
from ...core.media_refs import inspect_video
from ...core.models import GEMINI_VIDEO, VIDEO_V2, resolve_model
from ...core.video_duration import VideoDurationError, resolve_video_duration
from ...drivers.base import InputImage, ProgressCallback, VideoRequest
from ...errors import Conflict, InvalidRequest, NotFound
from ...services.container import Services
from ...services.events import current_job_id
from ...services.tasks import Task, note_media_phase
from ..deps import (
    credential_scope,
    get_services,
    model_gateway,
    public_base,
    require_non_edit_v1_key,
    submission_key,
)
from ..media_inputs import (
    Source,
    chat_prompt,
    chat_references,
    check_legacy,
    input_signature,
    ordered_sources,
    ratio,
    validate_aliases,
)
from ..media_v2 import (
    V2_DURATION_ERROR_DOC,
    V2_PARAMETERS,
    VIDEO_JOB_DOC,
    ClientDisconnected,
    IntakeDiag,
    admission_lock,
    check_task_scope,
    submit_v2,
)
from ..media_v2 import task_view as _task_view
from ..schemas import VideoCreateRequest

router = APIRouter(tags=["videos"], dependencies=[Depends(require_non_edit_v1_key)])
GEMINI_MAX_SECONDS = 10


async def _prompt_output(prompt: str, data: bytes, requested: int | None = None) -> dict[str, Any]:
    """Report chat output independently of model identity. Never replay a mismatch."""
    try:
        requested = requested or resolve_video_duration(prompt).seconds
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


def _check_gemini(body: VideoCreateRequest) -> VideoCreateRequest:
    """Refuse what Gemini cannot do, rather than ignore it and spend the quota.

    Returns the request with the length to make, also when only the prompt names it.
    """
    try:
        seconds = resolve_video_duration(body.prompt, body.duration, body.seconds, chat=True).seconds
    except VideoDurationError as exc:
        if exc.code == "duration_conflict":
            raise
        seconds = body.duration or body.seconds  # the prompt is unclear about it
    if seconds and seconds > GEMINI_MAX_SECONDS:
        raise InvalidRequest(f"Gemini makes videos of 1 to {GEMINI_MAX_SECONDS} seconds.",
                             code="duration_out_of_range")
    if (body.aspect_ratio or body.size or "16:9") not in ("16:9", "9:16"):
        raise InvalidRequest("Gemini video supports 16:9 and 9:16 only.", code="invalid_ratio")
    if body.reference_videos or body.reference_video_ids or body.reference_audios or body.previous_video:
        raise InvalidRequest("Gemini video takes image references only.", code="unsupported_reference")
    return body.model_copy(update={"duration": seconds, "seconds": None})


def _check_chat_existing(svc: Services, key: str | None, signature: str) -> Task | None:
    if not key:
        return None
    existing = svc.tasks.find_persisted_by_key("video", key)
    if existing is None:
        return None
    if existing.request.get("model") == VIDEO_V2:
        raise Conflict("Key already used with another model.", code="idempotency_conflict")
    existing_sig = existing.request.get("signature")
    if existing_sig is not None and existing_sig != signature:
        raise Conflict("This key was already used with other inputs.", code="idempotency_conflict")
    return existing


@router.post("/v1/videos", openapi_extra={"parameters": V2_PARAMETERS},
             responses={200: VIDEO_JOB_DOC, 422: V2_DURATION_ERROR_DOC})
async def create_video(body: VideoCreateRequest, request: Request,
                       svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    spec = resolve_model(body.model, "video")
    if spec.id == VIDEO_V2:
        return await submit_v2(body, request, svc)
    request.state.model = body.model or spec.id
    gateway = model_gateway(request, svc, spec.id)
    if spec.id == GEMINI_VIDEO:
        body = _check_gemini(body)
        if svc.gemini and (out := svc.gemini.video_quota_error()):
            raise out
    diag = IntakeDiag(request.url.path, body.model or spec.id, request)
    try:
        t_parse = time.perf_counter()
        has_refs = bool(
            body.reference_images or body.reference_videos or body.reference_video_ids
            or body.reference_audios or body.previous_video
        )
        sources: list[Source] = []
        if has_refs:
            if body.previous_video:
                raise InvalidRequest("Use reference_videos for default chat. Continuation requires V2.",
                                     code="unsupported_reference")
            resolve_video_duration(body.prompt, body.duration, body.seconds, chat=True)
            sources = ordered_sources(
                body, sample_video_reuse_enabled=svc.settings.sample_video_reuse_enabled,
            )
            validate_aliases(body.prompt, sources)
        else:
            check_legacy(body)
        diag.set_sources(sources)
        resolved_size = ratio(body) if body.aspect_ratio else body.size
        diag.mark("parse", time.perf_counter() - t_parse)

        key = submission_key(request)
        scope = credential_scope(request)
        frame_ref = None if has_refs else (body.image or body.input_reference)
        sig_meta = {
            "model": spec.id,
            "prompt": body.prompt,
            "size": resolved_size,
            "duration": body.duration or body.seconds,
            "scope": scope,
        }
        sig_sources: list[Source] = (
            sources if has_refs
            else ([{"kind": "image", "role": "first_frame", "name": "", "source": frame_ref}] if frame_ref else [])
        )
        t_sig = time.perf_counter()
        signature = await asyncio.to_thread(input_signature, sig_meta, sig_sources)
        diag.mark("sig", time.perf_counter() - t_sig)

        if existing := _check_chat_existing(svc, key, signature):
            diag.replayed = True
            request.state.task_id = existing.id
            return _task_view(existing)

        async with admission_lock(svc, "video", key):
            if existing := _check_chat_existing(svc, key, signature):
                diag.replayed = True
                request.state.task_id = existing.id
                return _task_view(existing)

            t_decode = time.perf_counter()
            refs = await chat_references(body, request, svc, sources=sources) if has_refs else []
            first_frame = InputImage(*(await load_image_ref(frame_ref))) if frame_ref and not refs else None
            diag.mark("decode", time.perf_counter() - t_decode)
            diag.raw_bytes = sum(len(r.data) for r in refs) + (len(first_frame.data) if first_frame else 0)

            clean_body = body.model_copy(update={
                "image": None, "input_reference": None, "reference_images": [],
                "reference_videos": [], "reference_video_ids": [], "reference_audios": [],
                "size": resolved_size,
            })
            base = public_base(request)
            duration = clean_body.duration or clean_body.seconds or 5
            prompt_tokens = max(1, len(clean_body.prompt) // 4)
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

                req = VideoRequest(
                    prompt=chat_prompt(clean_body.prompt, refs), model=spec.id, size=clean_body.size, references=refs,
                    duration=clean_body.duration or clean_body.seconds, first_frame=first_frame,
                    timeout=svc.settings.video_timeout, on_progress=on_prog,
                )
                tok = current_job_id.set(job_id)
                try:
                    result = await gateway.generate_video(req)
                    name = await asyncio.to_thread(svc.media.save, result.data, result.mime, prefix="vid")
                    note_media_phase(localArtifact={"routerResultId": name, "kind": "video", "mime": result.mime,
                                                    "sha256": hashlib.sha256(result.data).hexdigest(), "size": len(result.data)})
                    media_url = f"{base}/v1/media/{name}"
                    timing = (
                        await _prompt_output(clean_body.prompt, result.data, req.duration)
                        if req.duration is None or spec.id == GEMINI_VIDEO else {})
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
                "model": spec.id, "prompt": clean_body.prompt, "size": clean_body.size,
                "duration": clean_body.duration or clean_body.seconds,
                "has_first_frame": bool(first_frame or (refs and refs[0].role == "first_frame")),
                "references": len(refs) + int(first_frame is not None),
                "signature": signature,
            }
            if await request.is_disconnected():
                if existing := _check_chat_existing(svc, key, signature):
                    diag.replayed = True
                    request.state.task_id = existing.id
                    return _task_view(existing)
                raise ClientDisconnected("Client disconnected before task commit.")
            if spec.id != GEMINI_VIDEO:
                svc.pool.require_ready("video")
            t_persist = time.perf_counter()
            try:
                task = svc.tasks.submit("video", request_meta, runner, idempotency_key=key)
            except Conflict:
                if existing := _check_chat_existing(svc, key, signature):
                    diag.replayed = True
                    request.state.task_id = existing.id
                    return _task_view(existing)
                raise
            finally:
                diag.mark("persist", time.perf_counter() - t_persist)
            job_id_holder.append(task.id)
            svc.events.start_job(
                task.id,
                kind="video",
                model=spec.id,
                prompt=clean_body.prompt[:140],
                key_name=key_name,
            )
            request.state.task_id = task.id
            return _task_view(task)
    except BaseException as exc:
        diag.fail(exc)
        raise
    finally:
        diag.emit()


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

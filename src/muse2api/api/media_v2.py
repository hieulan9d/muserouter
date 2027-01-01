"""Exact V2 admission, durable execution and response adapter. Never a legacy fallback."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from weakref import WeakKeyDictionary

from fastapi import Request

from ..accounts.media import MediaDescriptor
from ..core.image_checks import validate_prompt
from ..core.media_refs import MAX_IMAGE_BYTES, load_references
from ..core.models import IMAGE_V2, MEDIA_V2, VIDEO_V2
from ..core.video_duration import MAX_SECONDS as MAX_VIDEO_SECONDS
from ..core.video_duration import resolve_video_duration
from ..drivers.base import ImageRequest, InputImage, ProgressCallback, VideoRequest
from ..errors import (
    AccountUnavailable,
    Conflict,
    InvalidRequest,
    Muse2APIError,
    NotFound,
    UpstreamRefused,
    UpstreamTimeout,
)
from ..services.container import Services
from ..services.events import current_job_id
from ..services.media_output import (
    artifact_store,
    job_result_url,
    public_evidence,
    read_verified,
    verify_output,
)
from ..services.tasks import Task, TaskStatus, note_media_phase
from .deps import credential_scope, submission_key
from .media_inputs import (
    MediaBody,
    Source,
    input_signature,
    make_upload_resolver,
    ordered_sources,
    ratio,
    validate_aliases,
)
from .schemas import ImageGenerationRequest, VideoCreateRequest

log = logging.getLogger("muse2api.intake")

V2_PARAMETERS = [{"in": "header", "name": "Idempotency-Key", "required": False,
                  "description": "Required for V2 POST requests. Reuse only for the same operation and inputs.",
                  "schema": {"type": "string", "pattern": "^[!-~]{1,200}$"}}]
V2_DURATION_ERROR_DOC = {"description": "Explicit V2 duration conflict, ambiguity, or noninteger/out-of-range request.",
                         "content": {"application/json": {"schema": {"type": "object", "required": ["error"],
                             "properties": {"error": {"type": "object", "required": ["code", "message"],
                                 "properties": {"code": {"type": "string", "enum": [
                                     "duration_conflict", "duration_ambiguous", "duration_out_of_range",
                                 ]}, "message": {"type": "string"}, "acceptance": {"const": "not_created"},
                                 "retryable": {"const": False}}}}}}}}
V2_DURATION_FIELDS = {
    "requested_duration": {"type": ["integer", "null"], "description": "Exact V2 seconds, null for Auto."},
    "duration_source": {"enum": ["prompt", "api", "both", "auto", None],
                        "description": "Null for historical V2 jobs that did not record provenance."},
    "actual_duration": {"type": ["number", "null"], "description": "Decoded video seconds when measured."},
}
VIDEO_JOB_DOC = {"description": "Video task. V2 adds duration intent and measured output metadata.",
                 "content": {"application/json": {"schema": {
                     "type": "object", "required": ["id", "status"],
                     "properties": {"id": {"type": "string"}, "status": {"type": "string"},
                                    **V2_DURATION_FIELDS,
                                    "result": {"type": ["object", "null"], "properties": {
                                        **V2_DURATION_FIELDS, "duration": {"type": "number"},
                                    }}},
                 }}}}


class ClientDisconnected(Muse2APIError):
    """Client closed the connection before task commit; aborted to avoid orphan dispatch."""

    status_code = 499
    error_type = "client_closed_request"
    code = "client_disconnected"


class _KeyLocks:
    """Per-(kind, key) async single-flight admission locks scoped to one TaskManager."""

    def __init__(self) -> None:
        self._locks: dict[tuple[str, str], tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def acquire(self, kind: str, key: str | None) -> AsyncIterator[None]:
        if not key:
            yield
            return
        slot = (kind, key)
        lock, waiters = self._locks.get(slot, (None, 0))
        if lock is None:
            lock = asyncio.Lock()
        self._locks[slot] = (lock, waiters + 1)
        try:
            async with lock:
                yield
        finally:
            cur_lock, cur_waiters = self._locks[slot]
            if cur_waiters <= 1:
                self._locks.pop(slot, None)
            else:
                self._locks[slot] = (cur_lock, cur_waiters - 1)


_KEY_LOCKS: WeakKeyDictionary[Any, _KeyLocks] = WeakKeyDictionary()


@asynccontextmanager
async def admission_lock(svc: Services, kind: str, key: str | None) -> AsyncIterator[None]:
    """Serialize concurrent in-flight admissions for the same (kind, idempotency_key)."""
    if not key:
        yield
        return
    registry = _KEY_LOCKS.get(svc.tasks)
    if registry is None:
        registry = _KeyLocks()
        _KEY_LOCKS[svc.tasks] = registry
    async with registry.acquire(kind, key):
        yield


class IntakeDiag:
    """Safe structured intake diagnostics. Never logs prompts, keys, headers, media bytes, or customer data."""

    def __init__(self, endpoint: str, model: str, request: Request) -> None:
        self.corr_id = secrets.token_hex(8)
        self.endpoint = endpoint
        self.model = model
        self._started = time.perf_counter()
        cl = request.headers.get("content-length", "")
        self.http_bytes: int | None = int(cl) if cl.isdigit() else None
        self.raw_bytes: int = 0
        self.file_counts: dict[str, int] = {"images": 0, "videos": 0, "audios": 0}
        self.timings_ms: dict[str, float] = {}
        self.status: int = 200
        self.error_code: str | None = None
        self.replayed: bool = False

    def set_sources(self, sources: list[Source]) -> None:
        self.file_counts = {
            "images": sum(1 for row in sources if row.get("kind") == "image"),
            "videos": sum(1 for row in sources if row.get("kind") == "video"),
            "audios": sum(1 for row in sources if row.get("kind") == "audio"),
        }

    def mark(self, stage: str, elapsed_seconds: float) -> None:
        self.timings_ms[stage] = round(elapsed_seconds * 1000, 2)

    def fail(self, exc: BaseException) -> None:
        if isinstance(exc, Muse2APIError):
            self.status = exc.status_code
            self.error_code = exc.code
        else:
            self.status = 500
            self.error_code = type(exc).__name__

    def emit(self) -> None:
        self.timings_ms["total"] = round((time.perf_counter() - self._started) * 1000, 2)
        payload: dict[str, Any] = {
            "corr_id": self.corr_id,
            "endpoint": self.endpoint,
            "model": self.model,
            "http_bytes": self.http_bytes,
            "raw_bytes": self.raw_bytes,
            "file_counts": self.file_counts,
            "timings_ms": self.timings_ms,
            "status": self.status,
            "replayed": self.replayed,
        }
        if self.error_code is not None:
            payload["error_code"] = self.error_code
        log.info("intake_diag %s", json.dumps(payload, separators=(",", ":")))


class _InputRejected(InvalidRequest):
    """A typed, checked input failed while no submission for its key was known."""

    def to_body(self) -> dict[str, Any]:
        body = super().to_body()
        body["error"]["acceptance"] = "not_created"
        body["error"]["category"] = "network" if self.code == "reference_connection_failed" else "content"
        return body


class MediaReadinessError(AccountUnavailable):
    def __init__(self, reason: str, delay: int | None = None) -> None:
        super().__init__(category=reason)
        known = {
            "model_unverified": ("media_model_unverified", "Model Muse V2 chưa được xác minh trên kênh này."),
            "combination_unsupported": ("media_combination_unsupported", "Không có tài khoản xác minh đúng tổ hợp tham chiếu này."),
            "network": ("media_pool_unavailable", "Chưa kết nối được tới kênh Muse phù hợp."),
            "provider": ("media_pool_unavailable", "Kênh Muse tạm thời chưa sẵn sàng."),
            "account": ("media_pool_unavailable", "Tạm thời không có tài khoản Muse đủ điều kiện."),
        }
        self.code, self.message = known.get(reason, ("media_pool_unavailable", "Kênh Muse chưa sẵn sàng nhận lệnh."))
        self.retry_after = delay if type(delay) is int and 1 <= delay <= 3600 else None

    def to_body(self) -> dict[str, Any]:
        body = super().to_body()
        body["error"]["retryable"] = self.retry_after is not None
        if self.retry_after is not None:
            body["error"]["retry_after_seconds"] = self.retry_after
        return body


def check_task_scope(task: Task, request: Request, message: str = "Task not found.") -> None:
    if task.request.get("model") in MEDIA_V2 and task.request.get("scope") != credential_scope(request):
        raise NotFound(message)


def task_view(task: Task) -> dict[str, Any]:
    evidence = public_evidence(task)
    error = task.error or {}
    is_v2 = task.request.get("model") in MEDIA_V2
    poll_after = (3 if not task.finished else max(5, round((task.execution.get("nextAt") or 0) - time.time()))
                  if task.execution.get("recovery") in {"scheduled_lookup", "pending_artifact_verification"} and
                  task.execution.get("attempt", 0) < 4 else None)
    acceptance = ("accepted" if task.status == TaskStatus.SUCCEEDED else error.get("acceptance", "unknown"))
    measured = task.execution.get("outputCheck") or {}
    video = task.request.get("model") == VIDEO_V2
    return {
        "id": task.id,
        "object": "image.task" if task.kind == "image" else "video",
        "status": task.status.value,
        "progress": task.progress,
        "created_at": int(task.created_at),
        "model": task.request.get("model"),
        "result": task.result,
        "error": task.error,
        **evidence,
        **({"updated_at": int(task.updated_at), "acceptance": acceptance, "retryable": error.get("retryable") is True,
            "poll_after_seconds": poll_after} if is_v2 else {}),
        **({"requested_duration": task.request.get("duration"),
            "duration_source": task.request.get("duration_source"),
            "actual_duration": measured.get("duration")} if video else {}),
        **({"execution": {key: task.execution[key] for key in ("state", "attempt", "delayMs", "recovery")
                          if key in task.execution}} if task.execution else {}),
    }


def _existing(svc: Services, kind: str, key: str | None, signature: str) -> Task | None:
    task = svc.tasks.find_persisted_by_key(kind, key)
    if task and task.request.get("signature") != signature:
        raise Conflict("This key was already used with other inputs or is held for reconciliation.",
                       code="idempotency_conflict")
    return task


def _require_v2_ready(svc: Services, req: ImageRequest | VideoRequest) -> None:
    if svc.driver.requires_account:
        row = svc.pool.preflight_media(req.model, getattr(req, "duration", None), req.size,
                                       tuple(MediaDescriptor.from_ref(ref) for ref in req.references))
        if row["state"] != "ready":
            raise MediaReadinessError(row.get("reason", "unknown"), row.get("retry_after_seconds"))
        if not svc.gateway.media_available(req.model):
            raise MediaReadinessError("model_unverified")
    try:
        svc.gateway.require_media_ready(req)
    except AccountUnavailable as exc:
        raise MediaReadinessError(exc.category) from None


async def _response(task: Task, body: MediaBody, request: Request, svc: Services, *,
                    replay: bool = True) -> dict[str, Any]:
    request.state.task_id = task.id
    if not isinstance(body, ImageGenerationRequest) or body.async_ or replay and not task.finished:
        return task_view(task)
    await svc.tasks.wait(task)
    if task.status != TaskStatus.SUCCEEDED or not task.result:
        error = task.error or {}
        failure = UpstreamRefused(f"{task.id}: {error.get('message', 'Image not verified.')}",
                                  code=error.get("code", "image_not_generated"),
                                  provider_code=error.get("providerCode"),
                                  muse_message=error.get("muse_message"))
        failure.acceptance = error.get("acceptance")
        raise failure
    result = dict(task.result, id=task.id, model=IMAGE_V2, **public_evidence(task))
    if body.response_format == "b64_json":
        item = result["data"][0]
        check = task.execution["outputCheck"]
        expires = check.get("expires_at")
        if type(expires) is int and expires <= time.time():
            raise NotFound("Tệp kết quả đã hết hạn.", code="result_not_found")
        store = artifact_store(task, svc.media, svc.private_media)
        data = await asyncio.to_thread(read_verified, store, check["artifact_id"], check, MAX_IMAGE_BYTES)
        if data is None:
            raise NotFound("Retained image no longer matches its receipt; no regeneration.")
        result["data"] = [{"b64_json": base64.b64encode(data).decode("ascii"),
                           "revised_prompt": item.get("revised_prompt")}]
    return result


async def _run(task: Task, req: ImageRequest | VideoRequest, svc: Services,
               progress: ProgressCallback) -> dict[str, Any]:
    def update(pct: int) -> None:
        progress(pct)
        svc.events.update_job(task.id, stage="generating", progress=pct)

    req.on_progress = update
    token = current_job_id.set(task.id)
    started = time.monotonic()
    try:
        if isinstance(req, ImageRequest):
            results = await svc.gateway.generate_image(req)
            if len(results) != 1:
                note_media_phase(phase="output_rejected")
                raise UpstreamRefused("Expected exactly one V2 image.", code="output_count_mismatch")
            item = results[0]
        else:
            item = await svc.gateway.generate_video(req)
        metrics = await verify_output(task, svc.private_media, item)
        url = job_result_url(task.id)
        mime = item.mime
        if task.kind == "image":
            result = {"created": int(time.time()), "count": 1,
                      "data": [{"url": url, "mime": mime, "revised_prompt": item.revised_prompt}]}
        else:
            result = {"url": url, **metrics}
        svc.events.finish_job(task.id, status="succeeded", media_url=url, media_mime=mime)
        return result
    except Muse2APIError:
        raise
    except (ConnectionError, TimeoutError) as exc:
        raise UpstreamTimeout("Submission requires reconciliation.", code="media_submission_unknown") from exc
    except Exception as exc:
        # Never expose URLs, provider data or command lines in task history.
        raise UpstreamRefused("Unexpected media failure; check the original task before retrying.",
                              code="media_submission_unknown") from exc
    finally:
        current_job_id.reset(token)
        note_media_phase(elapsedMs=round((time.monotonic() - started) * 1000))


async def submit_v2(body: MediaBody, request: Request, svc: Services,
                    uploads: list[Source] | None = None) -> dict[str, Any]:
    """Only the driver receives bytes. No URL, file path or encoded input enters task history."""
    image = isinstance(body, ImageGenerationRequest)
    kind, model = ("image", IMAGE_V2) if image else ("video", VIDEO_V2)
    request.state.model = model
    diag = IntakeDiag(request.url.path, model, request)
    try:
        t_parse = time.perf_counter()
        sources = ordered_sources(
            body, sample_video_reuse_enabled=svc.settings.sample_video_reuse_enabled,
        )
        if uploads is not None:
            if sources or not image:
                raise InvalidRequest("File and inline reference sources conflict.", code="reference_conflict")
            sources = uploads
        diag.set_sources(sources)
        size = ratio(body)
        background = body.background if isinstance(body, ImageGenerationRequest) else None
        if background == "transparent":
            raise InvalidRequest("Local background removal is legacy only.", code="unsupported_background")
        validate_prompt(body.prompt, sum(row["kind"] == "image" for row in sources))
        simulated = svc.driver.name == "mock" and not svc.driver.requires_account
        if simulated and len(sources) > 10:
            raise InvalidRequest("Mock profile: 10 files maximum in one combination.", code="reference_limit")
        scope = credential_scope(request)
        meta = {"model": model, "prompt": body.prompt, "size": size, "duration": None,
                "background": background, "scope": scope}
        tokens = request.headers.getlist("idempotency-key")
        if len(tokens) != 1 or not re.fullmatch(r"[!-~]{1,200}", tokens[0]):
            raise InvalidRequest("V2 requires one Idempotency-Key (1–200 printable ASCII characters, no spaces).",
                                 code="invalid_idempotency_key")
        key = submission_key(request)
        if isinstance(body, VideoCreateRequest):
            prior = svc.tasks.find_persisted_by_key(kind, key)
            if prior and prior.request.get("model") == VIDEO_V2 and "duration_source" not in prior.request:
                # Preserve the original reserved operation. The historical wire
                # signature used 10 for omitted duration; nothing from this
                # compatibility calculation reaches a new provider submission.
                prior_meta = {**meta, "duration": body.duration or body.seconds or 10}
                t_sig = time.perf_counter()
                prior_sig = await asyncio.to_thread(input_signature, prior_meta, sources)
                diag.mark("sig", time.perf_counter() - t_sig)
                if prior.request.get("signature") != prior_sig:
                    raise Conflict("Khóa tác vụ đã dùng với yêu cầu khác.", code="idempotency_conflict")
                diag.replayed = True
                return await _response(prior, body, request, svc)
            intent = resolve_video_duration(body.prompt, body.duration, body.seconds)
            meta.update(duration=intent.seconds, duration_source=intent.source)
        else:
            intent = None
        diag.mark("parse", time.perf_counter() - t_parse)

        t_sig = time.perf_counter()
        signature = await asyncio.to_thread(input_signature, meta, sources)
        diag.mark("sig", time.perf_counter() - t_sig)

        if existing := _existing(svc, kind, key, signature):
            diag.replayed = True
            return await _response(existing, body, request, svc)

        replayed_task: Task | None = None
        committed_task: Task | None = None
        ref_video_ids = set(body.reference_video_ids) if isinstance(body, VideoCreateRequest) else set()
        file_versions: dict[str, int] = {}

        async with admission_lock(svc, kind, key):
            if existing := _existing(svc, kind, key, signature):
                replayed_task = existing
            else:
                if key:
                    svc.tasks.reject_retired_key(kind, key)
                validate_aliases(body.prompt, sources)
                if (any(isinstance(source := row.get("source"), str) and source[:8].lower().startswith(("https://", "http://"))
                        for row in sources) and not svc.gateway.media_available(model)):
                    if existing := _existing(svc, kind, key, signature):
                        replayed_task = existing
                    else:
                        pool = svc.pool.availability(kind)
                        raise MediaReadinessError(pool.get("reason", "model_unverified"), pool.get("retry_after_seconds"))
                if replayed_task is None:
                    t_decode = time.perf_counter()
                    try:
                        refs = await load_references(
                            sources,
                            resolve_upload=make_upload_resolver(scope, svc, ref_video_ids, versions_out=file_versions),
                            probe_cache=svc.uploads,
                            scope=scope,
                        )
                    except InvalidRequest as exc:
                        # Only label checked references before insertion. If another request
                        # won the key while we awaited decoding/fetching, use its receipt or
                        # fail closed; never recast its outcome as "didn't send".
                        if existing := _existing(svc, kind, key, signature):
                            replayed_task = existing
                        else:
                            if key:
                                svc.tasks.ensure_admission_unclaimed(kind, key)
                            raise _InputRejected(exc.message, code=exc.code) from None
                    finally:
                        diag.mark("decode", time.perf_counter() - t_decode)
                if replayed_task is None:
                    diag.raw_bytes = sum(len(ref.data) for ref in refs)
                    manifest = []
                    for index, (src, ref) in enumerate(zip(sources, refs, strict=True)):
                        entry: dict[str, Any] = {
                            "order": index, "kind": ref.kind, "role": ref.role, "sha256": ref.sha256,
                            **({"name": ref.name} if ref.name else {}),
                        }
                        if src.get("from_reference_video_ids") and (fid := src.get("file_id")) in file_versions:
                            entry["file_version"] = file_versions[str(fid)]
                        manifest.append(entry)
                    meta.update(signature=signature, references=len(refs), input_manifest=manifest, simulated=simulated,
                                private_output=True, result_ttl_seconds=max(0, int(svc.settings.media_retention_days * 86400)))
                    req: ImageRequest | VideoRequest
                    if image:
                        req = ImageRequest(prompt=body.prompt, model=model, size=size, references=refs,
                                           timeout=svc.settings.image_timeout)
                    else:
                        assert intent is not None
                        first = next((InputImage(r.data, r.mime) for r in refs if r.role == "first_frame"), None)
                        # Wait budget is internal and separate from provider duration. Auto may
                        # return a long clip, so use the longest wait without setting any seconds.
                        wait_seconds = intent.seconds if intent.seconds is not None else MAX_VIDEO_SECONDS
                        timeout = svc.settings.video_timeout * max(1, wait_seconds / 10)
                        req = VideoRequest(prompt=body.prompt, model=model, size=size, duration=intent.seconds,
                                           duration_source=intent.source, first_frame=first, references=refs, timeout=timeout)
                    meta["timeout"] = req.timeout

                    async def runner(progress: ProgressCallback) -> dict[str, Any]:
                        assert committed_task is not None
                        return await _run(committed_task, req, svc, progress)

                    # A concurrent retry may have finished while inputs were being checked.
                    if existing := _existing(svc, kind, key, signature):
                        replayed_task = existing
                    else:
                        # Recheck after decoding, and again under the exact account lease.
                        try:
                            _require_v2_ready(svc, req)
                        except MediaReadinessError:
                            if existing := _existing(svc, kind, key, signature):
                                replayed_task = existing
                            else:
                                raise
                    if replayed_task is None:
                        if await request.is_disconnected():
                            if existing := _existing(svc, kind, key, signature):
                                replayed_task = existing
                            else:
                                raise ClientDisconnected("Client disconnected before task commit.")
                    if replayed_task is None:
                        t_persist = time.perf_counter()
                        try:
                            committed_task = svc.tasks.submit(kind, meta, runner, idempotency_key=key)
                        except Conflict:
                            if existing := _existing(svc, kind, key, signature):
                                replayed_task = existing
                            else:
                                raise
                        finally:
                            diag.mark("persist", time.perf_counter() - t_persist)
                        if committed_task is not None:
                            svc.events.start_job(committed_task.id, kind=kind, model=model, key_name=request.state.key_name)

        if replayed_task is not None:
            diag.replayed = True
            return await _response(replayed_task, body, request, svc)
        assert committed_task is not None
        return await _response(committed_task, body, request, svc, replay=False)
    except BaseException as exc:
        diag.fail(exc)
        raise
    finally:
        diag.emit()

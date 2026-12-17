"""Evidence required before a V2 task may be reported complete."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import time
from typing import Any

from ..core.media import MediaStore
from ..core.media_refs import MAX_IMAGE_BYTES, MAX_VIDEO_BYTES, inspect_image, inspect_video
from ..core.models import MEDIA_V2
from ..drivers.base import MediaResult
from ..errors import InvalidRequest, UpstreamRefused
from .tasks import Task, media_phase, note_media_phase

_DURATION_TOLERANCE = 0.25


def job_result_url(task_id: str) -> str:
    return f"/v1/jobs/{task_id}/result"


def artifact_store(task: Task, legacy: MediaStore, private: MediaStore) -> MediaStore:
    return private if task.request.get("private_output") is True else legacy


def checked_receipts(task: Task) -> list[dict[str, Any]] | None:
    """Never expose raw driver metadata. Require one distinct acknowledgement per byte digest."""
    expected = task.request.get("input_manifest", [])
    rows = task.execution.get("referenceReceipts", [])
    if not isinstance(rows, list) or len(rows) != len(expected):
        return None
    result = []
    seen = set()
    for fields, row in zip(expected, rows, strict=True):
        if not isinstance(row, dict):
            return None
        ident = row.get("id")
        if (not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", ident)
                or ident in seen or type(row.get("order")) is not int
                or any(fields[k] != row.get(k) for k in ("order", "sha256", "kind", "role"))):
            return None
        seen.add(ident)
        result.append({"id": ident, **fields})
    return result


def public_evidence(task: Task) -> dict[str, Any]:
    if task.request.get("model") not in MEDIA_V2:
        return {}
    actual = task.execution.get("actualModel")
    return {
        "requested_model": task.request["model"],
        "actual_model": actual if actual in MEDIA_V2 else None,
        "verification": "mock" if task.request.get("simulated") else
                        "verified" if task.status.value == "succeeded" else "unverified",
        "reference_receipts": checked_receipts(task) or [],
        "output_check": task.execution.get("outputCheck"),
        "elapsed_ms": task.execution.get("elapsedMs"),
    }


def _reject(code: str, message: str) -> None:
    # Provider returned bytes. This is a local acceptance failure, not permission to generate again.
    note_media_phase(phase="output_rejected")
    raise UpstreamRefused(message, code=code)


async def verify_output(task: Task, media: MediaStore, item: MediaResult, *,
                        retained_name: str | None = None) -> dict[str, Any]:
    """Preserve original bytes even when model, file, timeline or attachment proof is wrong."""
    mime = item.mime if item.mime in (
        "video/mp4", "video/webm", "video/quicktime", "image/jpeg", "image/png", "image/webp"
    ) else "application/octet-stream"
    name = retained_name or await asyncio.to_thread(
        media.save, item.data, mime, prefix="vid" if task.kind == "video" else "img"
    )
    artifact = {"routerResultId": name, "kind": task.kind, "mime": mime,
                "sha256": hashlib.sha256(item.data).hexdigest(), "size": len(item.data)}
    actual = item.actual_model if item.actual_model in MEDIA_V2 else None
    expected = task.request["model"]
    reported = task.execution.get("actualModel")
    metrics: dict[str, Any] = {"artifact_id": name, "sha256": artifact["sha256"], "size": artifact["size"]}
    if task.request.get("private_output") is True:
        metrics["download_url"] = job_result_url(task.id)
        if ttl := task.request.get("result_ttl_seconds"):
            created = int(media.path_of(name).stat().st_mtime) if retained_name else int(time.time())
            metrics["expires_at"] = created + ttl
    if task.kind == "video":
        metrics["requested_duration"] = task.request.get("duration")
        if "duration_source" in task.request:
            metrics["duration_source"] = task.request["duration_source"]
    note_media_phase(localArtifact=artifact, outputCheck=metrics, actualModel=actual)
    try:
        if task.kind == "video":
            info = await inspect_video(item.data)
        else:
            info = await asyncio.to_thread(inspect_image, item.data)
    except InvalidRequest:
        _reject("output_invalid", "The returned media could not be verified. Original retained; no automatic retry.")
        raise
    metrics.update({k: info[k] for k in ("duration", "width", "height", "fps", "audio", "mime") if k in info})
    if task.kind == "video":
        metrics["actual_duration"] = info["duration"]
    note_media_phase(outputCheck=metrics)
    if actual != expected or (reported is not None and reported != actual):
        _reject("output_model_mismatch", "Provider did not prove the requested model. Original retained.")
    if checked_receipts(task) is None:
        _reject("reference_receipt_mismatch", "Missing or mismatched attachment evidence. Original retained.")
    if item.kind != task.kind or info.get("mime") != mime or not mime.startswith(task.kind + "/"):
        _reject("output_invalid", "Output format differs from the declared type. Original retained.")
    if task.kind == "video":
        requested = metrics["requested_duration"]
        actual_seconds = metrics["actual_duration"]
        source = metrics.get("duration_source")
        # Old V2 jobs always persisted a concrete integer, so only those
        # records may omit the source. A null from an incomplete row is not Auto.
        duration_known = (source == "auto" if requested is None else
                          type(requested) is int and 4 <= requested <= 30 and
                          ("duration_source" not in task.request or source in ("prompt", "api", "both")))
        if "duration" not in task.request or not duration_known:
            _reject("output_duration_unverified", "Không xác minh được thời lượng đã yêu cầu. Bản gốc được giữ lại.")
        if type(actual_seconds) not in (int, float) or not math.isfinite(actual_seconds) or actual_seconds <= 0:
            _reject("output_invalid", "Không đo được thời lượng video. Bản gốc được giữ lại.")
        # Auto means no requested duration, not a tolerance exemption on any
        # concrete value, a 5/10s default, or a replacement for artifact checks.
        if requested is not None and abs(actual_seconds - requested) > _DURATION_TOLERANCE:
            _reject("output_duration_mismatch", "Thời lượng thực tế khác yêu cầu. Bản gốc được giữ lại.")
    if ratio := task.request.get("size"):
        w, h = map(int, ratio.split(":"))
        # Permit encoder alignment/padding; reject the wrong aspect ratio.
        if abs((info["width"] / info["height"]) / (w / h) - 1) > 0.025:
            _reject("output_ratio_mismatch", "Actual aspect ratio differs from the request. Original retained.")
    return metrics


def read_verified(media: MediaStore, name: str, expected: dict[str, Any], limit: int) -> bytes | None:
    """Only an exact, bounded, locally retained file; no provider-controlled fetch on recovery."""
    path = media.path_of(name)
    stat = path.lstat()
    if (path.is_symlink() or getattr(stat, "st_file_attributes", 0) & 0x400
            or stat.st_nlink != 1 or path.resolve().parent != media.root.resolve()
            or type(expected.get("size")) is not int or stat.st_size != expected["size"]
            or not 0 < stat.st_size <= limit):
        return None
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) != stat.st_size or hashlib.sha256(data).hexdigest() != expected.get("sha256"):
        return None
    return data


async def verify_recovered(task: Task, media: MediaStore, result: dict[str, Any]) -> dict[str, Any] | None:
    """After an exact read-only remote match, independently verify the original bytes and receipt.

    Return a sanitized update. Do not mutate a task while its owner could clear it.
    """
    video = task.kind == "video"
    if not video and len(result["data"]) != 1:
        return None
    row = result if video else result["data"][0]
    name = row["url"].rsplit("/", 1)[-1]
    if result.get("actual_model") not in MEDIA_V2 or row.get("mime") != media.mime_of(name):
        return None
    data = await asyncio.to_thread(read_verified, media, name, row, MAX_VIDEO_BYTES if video else MAX_IMAGE_BYTES)
    if data is None:
        return None
    item = MediaResult(data, row["mime"], "video" if video else "image", actual_model=result["actual_model"])
    evidence: dict[str, Any] = {}
    token = media_phase.set(lambda **fields: evidence.update(fields))
    try:
        metrics = await verify_output(task, media, item, retained_name=name)
    except UpstreamRefused as exc:
        return {"execution": evidence, "error": {"code": exc.code, "message": exc.message}}
    finally:
        media_phase.reset(token)
    safe = {"url": metrics.get("download_url", row["url"]), "mime": item.mime}
    payload = ({**safe, **metrics} if video else
               {"created": int(task.created_at), "count": 1, "data": [safe]})
    return {"execution": evidence, "result": payload}

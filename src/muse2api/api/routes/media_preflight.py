"""Read-only V2 request inspection; never leases an account or fetches a remote reference."""

from __future__ import annotations

import time
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ...accounts.media import MediaDescriptor
from ...core.image_checks import validate_prompt
from ...core.media_refs import (
    MAX_AUDIO_BYTES,
    MAX_IMAGE_BYTES,
    MAX_SECONDS,
    MAX_TOTAL_BYTES,
    MAX_TOTAL_SECONDS_PER_KIND,
    MAX_VIDEO_BYTES,
    load_references,
)
from ...core.models import IMAGE_V2, V2_RATIOS
from ...core.video_duration import MAX_SECONDS as MAX_VIDEO_SECONDS
from ...core.video_duration import MIN_SECONDS as MIN_VIDEO_SECONDS
from ...core.video_duration import DurationSource, resolve_video_duration
from ...errors import InvalidRequest
from ...services.container import Services
from ..deps import credential_scope, get_services, require_api_key
from ..media_inputs import ordered_sources, ratio, validate_aliases
from ..media_v2 import V2_DURATION_ERROR_DOC, IntakeDiag
from ..schemas import ImagePreflightRequest, VideoPreflightRequest

router = APIRouter(tags=["media"], dependencies=[Depends(require_api_key)])
PreflightRequest = Annotated[ImagePreflightRequest | VideoPreflightRequest, Field(discriminator="model")]
_LIMITS = {"image": MAX_IMAGE_BYTES, "video": MAX_VIDEO_BYTES, "audio": MAX_AUDIO_BYTES}
_KIND = Literal["image", "video", "audio"]
_STATE = Literal["ready", "unavailable", "unknown"]
_VERIFICATION = Literal["verified", "mock", "unverified"]


class CheckedReference(BaseModel):
    kind: _KIND
    role: str
    order: int
    name: str | None = None
    verification: Literal["verified", "unverified"]
    mime: str | None = None
    size: int | None = None
    sha256: str | None = None
    width: int | None = None
    height: int | None = None
    duration: float | None = None


class PreflightResponse(BaseModel):
    object: Literal["media.preflight"] = "media.preflight"
    model: str
    size: str | None
    duration: int | None
    requested_duration: int | None = None
    duration_source: DurationSource | None = None
    available: bool
    state: _STATE
    verification: _VERIFICATION
    reason: str | None
    checked_at: int
    evidence_checked_at: float | None = None
    retry_after_seconds: int | None = None
    limits: dict[str, Any]
    warnings: list[str]
    references: list[CheckedReference]


def _limits(model: str, mock: bool, *, sample_video_reuse_enabled: bool = False) -> dict[str, Any]:
    image = model in (IMAGE_V2, "muse-image")
    return {
        "scope": "router_ceilings_not_provider_grants",
        "max_images": 10, "max_videos": 0 if image else 5, "max_audios": 0 if image else 5,
        "max_total_bytes": MAX_TOTAL_BYTES, "max_reference_bytes": _LIMITS,
        "max_reference_seconds": MAX_SECONDS, "max_total_seconds_per_kind": MAX_TOTAL_SECONDS_PER_KIND,
        "ratios": V2_RATIOS,
        "reference_video_ids": sample_video_reuse_enabled,
        **({"n": 1} if image else {"min_seconds": 1 if model == "muse-video" else MIN_VIDEO_SECONDS,
                                  "max_seconds": 60 if model == "muse-video" else MAX_VIDEO_SECONDS,
                                  "allow_auto": True}),
        **({"max_total_files": 10} if mock else {}),
    }


def _remote(source: str) -> bool:
    if "://" not in source:
        return False
    try:
        url = urlsplit(source)
        # Only syntax, never DNS. HTTP remains readable for earlier Phase 1 clients;
        # new deployments should use HTTPS or uploaded files.
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
            raise ValueError
        _ = url.port
    except ValueError:
        raise InvalidRequest("Địa chỉ tệp tham chiếu không hợp lệ.", code="invalid_reference") from None
    return True


@router.post("/v1/media/preflight", response_model=PreflightResponse, responses={422: V2_DURATION_ERROR_DOC})
async def preflight(body: PreflightRequest, request: Request,
                    svc: Annotated[Services, Depends(get_services)]) -> PreflightResponse:
    """Check exact supplied files and current channel evidence without creating a job.

    No Idempotency-Key, account credentials, quota consumption or remote fetch.
    Use POST /v1/files if URL metadata must be verified in this step.
    """
    model = "muse-video" if body.model == "muse" else body.model
    request.state.model = model
    diag = IntakeDiag(request.url.path, model, request)
    try:
        t_parse = time.perf_counter()
        sources = ordered_sources(
            body, sample_video_reuse_enabled=svc.settings.sample_video_reuse_enabled,
        )
        diag.set_sources(sources)
        validate_prompt(body.prompt, sum(row["kind"] == "image" for row in sources))
        validate_aliases(body.prompt, sources)
        if isinstance(body, ImagePreflightRequest) and body.background == "transparent":
            raise InvalidRequest("V2 chưa hỗ trợ tách nền.", code="unsupported_background")
        size = ratio(body)
        intent = (resolve_video_duration(body.prompt, body.duration, body.seconds, chat=model == "muse-video")
                  if isinstance(body, VideoPreflightRequest) else None)
        seconds = intent.seconds if intent else None
        mock = svc.driver.name == "mock" and not svc.driver.requires_account
        default_chat = model in ("muse-image", "muse-video")
        if default_chat and isinstance(body, VideoPreflightRequest) and body.previous_video:
            raise InvalidRequest("Continuation requires V2.", code="unsupported_reference")
        if mock and not default_chat and len(sources) > 10:
            raise InvalidRequest("Bộ mô phỏng chấp nhận tối đa 10 tệp tổng cộng.", code="reference_limit")
        diag.mark("parse", time.perf_counter() - t_parse)
        scope = credential_scope(request)
        remote: set[int] = set()
        inline: list[tuple[int, dict[str, str | bytes]]] = []
        rows: list[dict[str, Any]] = []
        t_decode = time.perf_counter()
        for i, item in enumerate(sources):
            row: dict[str, Any] = {
                "kind": item["kind"], "role": item["role"], "order": i, "name": item["name"] or None,
                "verification": "unverified",
            }
            if file_id := item.get("file_id"):
                if item.get("from_reference_video_ids"):
                    info = await svc.uploads.stat_for_caller(scope, str(file_id), allow_admin_sample=True)
                else:
                    info = await svc.uploads.stat(scope, str(file_id))
                if info.kind != item["kind"]:
                    raise InvalidRequest("Loại tệp tải lên không khớp vai trò.", code="invalid_reference")
                row.update(verification="verified", mime=info.mime, size=info.size, sha256=info.sha256,
                           width=info.width, height=info.height, duration=info.duration)
            elif isinstance(source := item.get("source"), str) and _remote(source):
                remote.add(i)
            elif not body.describe_only:
                inline.append((i, item))
            rows.append(row)

        # Decode each inline item once. HTTPS refs never reach the decoder or the filesystem.
        checked = await load_references(
            [item for _, item in inline],
            probe_cache=svc.uploads,
            scope=scope,
        )
        diag.mark("decode", time.perf_counter() - t_decode)
        for (i, _), item in zip(inline, checked, strict=True):
            rows[i].update(verification="verified", mime=item.mime, size=len(item.data), sha256=item.sha256,
                           width=item.width, height=item.height, duration=item.duration_seconds)
        del checked
        actual = [row for row in rows if row["verification"] == "verified"]
        diag.raw_bytes = sum(row["size"] for row in actual)
        if len({row["sha256"] for row in actual}) != len(actual):
            raise InvalidRequest("Nội dung tệp tham chiếu trùng nhau.", code="duplicate_reference")
        if sum(row["size"] for row in actual) > MAX_TOTAL_BYTES or any(
            sum(row["duration"] or 0 for row in actual if row["kind"] == kind) > MAX_TOTAL_SECONDS_PER_KIND
            for kind in ("audio", "video")
        ):
            raise InvalidRequest("Vượt trần tổng dung lượng hoặc thời lượng tệp.", code="reference_limit")
        warnings = ["Chỉ kiểm tra; Router sẽ kiểm tra lại khi nhận lệnh tạo."]
        if remote:
            warnings.append("URL từ xa chưa được tải; tải tệp lên Router nếu cần xác minh ngay.")
        if body.describe_only and len(actual) + len(remote) < len(rows):
            warnings.append("Chỉ kiểm tra mô tả; chưa xác minh byte của tệp inline.")
        if any(row["kind"] == "audio" for row in rows):
            warnings.append("Audio chỉ làm tham chiếu; không bảo đảm giữ nguyên tệp hoặc khớp khẩu hình.")
        evidence: dict[str, Any] = {}
        if len(actual) != len(rows):
            state, reason = "unknown", "reference_metadata_unverified"
        elif default_chat:
            pool = svc.pool.availability("video" if model == "muse-video" else "image")
            state, reason = ("ready", None) if mock or pool["state"] == "ready" else ("unknown", pool.get("reason"))
            warnings.append("Kiểm tra đầu vào và phiên chat. Muse sẽ kiểm tra tệp khi tải lên. Không xác minh phiên bản model.")
        elif mock and svc.gateway.media_available(model):
            state, reason = "ready", None
            warnings.append("Chỉ mô phỏng; không chứng minh Muse web.")
        elif svc.driver.requires_account:
            descriptors = tuple(MediaDescriptor(row["kind"], row["role"], row["mime"], row["size"],
                                                row["duration"], row["sha256"]) for row in actual)
            evidence = svc.pool.preflight_media(model, seconds, size, descriptors)
            state, reason = evidence["state"], evidence.get("reason")
            if state == "ready" and not svc.gateway.media_available(model):
                state, reason = "unknown", "model_unverified"
        else:
            state, reason = "unknown", "model_unverified"
        return PreflightResponse(
            model=body.model, size=size, duration=seconds, requested_duration=seconds,
            duration_source=intent.source if intent else None, available=state == "ready", state=state,
            verification=("mock" if mock else "unverified" if default_chat else "verified") if state == "ready" else "unverified",
            reason=reason, checked_at=int(time.time()), evidence_checked_at=evidence.get("checked_at"),
            retry_after_seconds=evidence.get("retry_after_seconds"),
            limits=_limits(
                model,
                mock and not default_chat,
                sample_video_reuse_enabled=svc.settings.sample_video_reuse_enabled,
            ),
            warnings=warnings, references=[CheckedReference(**row) for row in rows],
        )
    except BaseException as exc:
        diag.fail(exc)
        raise
    finally:
        diag.emit()

"""Translate a public V2 request into one unambiguous, ordered attachment list."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

from starlette.datastructures import FormData, UploadFile

from ..accounts.media import ROLES
from ..core.media_refs import MAX_IMAGE_BYTES, MAX_TOTAL_BYTES, MediaReference, load_references
from ..core.models import V2_RATIOS
from ..errors import InvalidRequest
from .schemas import (
    ImageGenerationRequest,
    MediaReferenceInput,
    ReferenceSource,
    VideoCreateRequest,
)

Source = dict[str, str | bytes]
MediaBody = ImageGenerationRequest | VideoCreateRequest
_ALIAS = re.compile(r"[^\W\d][\w-]{0,63}", re.UNICODE)
_ALIAS_USE = re.compile(r"(?<![\w.@])@([^\W\d][\w-]*)", re.UNICODE)
_FILE_ID_RE = re.compile(r"^file_[a-f0-9]{32}$", re.ASCII)


def make_upload_resolver(
    scope: str,
    svc: Any,
    ref_video_ids: set[str],
    versions_out: dict[str, int] | None = None,
):
    """Resolve tenant uploads or (for reference_video_ids) caller + admin sample videos."""
    async def _resolve(file_id: str, kind: str, limit: int) -> Any:
        if kind == "video" and file_id in ref_video_ids:
            stored = await svc.uploads.acquire_for_caller(scope, file_id, allow_admin_sample=True)
            if stored.meta.kind != "video":
                raise InvalidRequest("Loại tệp tải lên không khớp vai trò.", code="invalid_reference")
            if stored.meta.size > limit:
                raise InvalidRequest("Reference file exceeds Router size limits.", code="reference_limit")
            if versions_out is not None:
                versions_out[file_id] = stored.meta.version
            return stored
        return await svc.uploads.acquire(scope, file_id, expected_kind=kind, limit=limit)
    return _resolve


async def chat_references(
    body: MediaBody,
    request: Any,
    svc: Any,
    *,
    sources: list[Source] | None = None,
) -> list[MediaReference]:
    """Validate full payload before any browser dispatch, including scoped file handles."""
    from .deps import credential_scope

    if sources is None:
        sources = ordered_sources(
            body, sample_video_reuse_enabled=svc.settings.sample_video_reuse_enabled,
        )
    validate_aliases(body.prompt, sources)
    scope = credential_scope(request)
    ref_video_ids = set(body.reference_video_ids) if isinstance(body, VideoCreateRequest) else set()
    return await load_references(
        sources,
        resolve_upload=make_upload_resolver(scope, svc, ref_video_ids),
        probe_cache=svc.uploads,
        scope=scope,
    )


def chat_prompt(prompt: str, refs: list[MediaReference]) -> str:
    # The default web composer supports role instructions through text only.
    labels = [f"{i}. {ref.kind} ({ref.role})" + (f" @{ref.name}" if ref.name else "")
              for i, ref in enumerate(refs, 1)]
    if not any(ref.name or ref.role != "reference" for ref in refs):
        return prompt
    return prompt + "\n\nAttachments in order:\n" + "\n".join(labels)


def check_legacy(body: MediaBody) -> None:
    """Do not silently consume paid legacy work after discarding explicit V2 media."""
    if body.reference_images or (isinstance(body, VideoCreateRequest) and (
        body.reference_audios or body.reference_videos or body.reference_video_ids or body.previous_video is not None
    )) or any(value for key, value in (body.model_extra or {}).items() if (
        key.startswith("reference_") or key in {"previous_video", "input_reference", "references"}
    )):
        raise InvalidRequest("Typed references require an explicit matching V2 model.", code="unsupported_reference")


def ratio(body: MediaBody) -> str | None:
    if body.size is not None and body.aspect_ratio is not None and body.size != body.aspect_ratio:
        raise InvalidRequest("size and aspect_ratio conflict.", code="ratio_conflict")
    value = body.size if body.size is not None else body.aspect_ratio
    if value is not None and value not in V2_RATIOS:
        raise InvalidRequest("V2 ratio must be one of " + ", ".join(V2_RATIOS), code="invalid_ratio")
    return value


def _item(kind: str, ref: ReferenceSource, default: str = "reference") -> tuple[int | None, Source]:
    if isinstance(ref, MediaReferenceInput):
        source, file_id, name, role, order = ref.source, ref.file_id, ref.name or "", ref.role or default, ref.order
    else:
        source, file_id, name, role, order = ref, None, "", default, None
    if file_id is None and (not isinstance(source, str) or not source.strip()):
        raise InvalidRequest("Missing attachment source.", code="missing_reference")
    if default != "reference" and role != default:
        raise InvalidRequest("Incorrect role for this reference field.", code="invalid_reference_role")
    item: Source = {"kind": kind, "role": role, "name": name}
    if file_id is not None:
        item["file_id"] = file_id
    elif source is not None:
        item["source"] = source
    return order, item


def _validate(items: list[Source], image_job: bool) -> list[Source]:
    # These are Router hard ceilings, not evidence of a web subscription or combination.
    for kind, limit in (("image", 10), ("video", 5), ("audio", 5)):
        if sum(row["kind"] == kind for row in items) > limit:
            raise InvalidRequest(f"V2 accepts at most {limit} {kind} references including reserved roles.",
                                 code="reference_limit")
    singleton = set()
    for index, item in enumerate(items):
        role, name = str(item["role"]), str(item["name"])
        if role not in ROLES[str(item["kind"])] or (image_job and role in {"first_frame", "last_frame"}):
            raise InvalidRequest("Role is invalid for the file type or model.", code="invalid_reference_role")
        if role in {"first_frame", "last_frame", "previous_video"}:
            if role in singleton or (role == "first_frame" and index != 0):
                raise InvalidRequest("Only one of each frame/continuation role; first_frame must be first.",
                                     code="invalid_reference_order")
            singleton.add(role)
        if name and (len(name) > 80 or not name.strip() or re.search(r"[\x00-\x1f\x7f/\\]", name)):
            raise InvalidRequest("Reference label must be safe text, not a path.", code="invalid_reference_name")
    return items


def ordered_sources(body: MediaBody, *, sample_video_reuse_enabled: bool = False) -> list[Source]:
    """Validate structure before any fetch. No dropping, role inference or truncation."""
    is_image = isinstance(body, ImageGenerationRequest)
    extra = set(body.model_extra or {})
    if not is_image:
        extra -= {"async", "user"}
    if extra:
        raise InvalidRequest("Unsupported V2 request field.", code="unsupported_parameter")
    ordered = [_item("image", ref) for ref in body.reference_images]
    prefix = []
    if isinstance(body, ImageGenerationRequest):
        if body.n != 1:
            raise InvalidRequest("V2 requires n=1 until batch receipts are verified.", code="unsupported_batch")
        if body.image is not None:
            if ordered:
                raise InvalidRequest("Use image or reference_images, not both.", code="reference_conflict")
            images = body.image if isinstance(body.image, list) else [body.image]
            ordered = [_item("image", ref) for ref in images]
    else:
        first = body.image if body.image is not None else body.input_reference
        if first is not None:
            prefix.append(_item("image", first, "first_frame")[1])
        if body.reference_video_ids:
            if not sample_video_reuse_enabled:
                raise InvalidRequest(
                    "Sample video reuse via reference_video_ids is currently disabled.",
                    code="feature_disabled",
                )
            if body.reference_videos:
                raise InvalidRequest(
                    "Use either reference_video_ids or reference_videos, not both.",
                    code="mixed_video_input_modes",
                )
            for fid in body.reference_video_ids:
                if not isinstance(fid, str) or not _FILE_ID_RE.fullmatch(fid):
                    raise InvalidRequest(
                        "Invalid reference_video_ids entry; expected file_<32-hex>.",
                        code="invalid_file_id",
                    )
                ordered.append((None, {
                    "kind": "video",
                    "role": "reference",
                    "name": "",
                    "file_id": fid,
                    "from_reference_video_ids": "1",
                }))
        ordered.extend(_item("video", ref) for ref in body.reference_videos)
        ordered.extend(_item("audio", ref) for ref in body.reference_audios)
        if body.previous_video is not None:
            ordered.append(_item("video", body.previous_video, "previous_video"))
    if any(index is not None for index, _ in ordered):
        if {index for index, _ in ordered} != set(range(len(ordered))):
            raise InvalidRequest("Provide unique contiguous global orders 0..N-1 for every reference.",
                                 code="invalid_reference_order")
        ordered.sort(key=lambda pair: pair[0] or 0)
    return _validate(prefix + [item for _, item in ordered], is_image)


def _fold_alias(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def validate_aliases(prompt: str, items: list[Source]) -> None:
    """Names bind prompt references to exact Router input slots, not to provider UI tokens."""
    labels = set()
    for item in items:
        label = str(item["name"]).strip()
        if not label:
            continue
        folded = _fold_alias(label)
        if folded in labels:
            raise InvalidRequest("Tên tệp tham chiếu bị trùng.", code="duplicate_reference_name")
        labels.add(folded)
    for match in _ALIAS_USE.finditer(unicodedata.normalize("NFC", prompt)):
        alias = match.group(1)
        if not _ALIAS.fullmatch(alias) or _fold_alias(alias) not in labels:
            raise InvalidRequest("Tên @ trong mô tả không khớp tệp tham chiếu.", code="unknown_reference_name")


async def edit_sources(form: FormData, files: list[UploadFile]) -> list[Source]:
    """Multipart order is wire order. Optional role/name fields must align one-to-one."""
    if not 1 <= len(files) <= 10:
        raise InvalidRequest("V2 edits require 1–10 images.", code="reference_limit")
    fields = {"image", "image[]", "reference_images", "reference_images[]"}
    if any((isinstance(value, UploadFile) != (field in fields)) for field, value in form.multi_items()):
        raise InvalidRequest("Unexpected multipart reference field.", code="invalid_reference")
    roles = form.getlist("role") or ["reference"] * len(files)
    names = form.getlist("name") or [""] * len(files)
    if len(roles) != len(files) or len(names) != len(files):
        raise InvalidRequest("Provide role/name once per file or not at all.", code="invalid_reference_order")
    items: list[Source] = []
    total = 0
    for index, file in enumerate(files):
        limit = min(MAX_IMAGE_BYTES, MAX_TOTAL_BYTES - total)
        if limit <= 0 or (file.size is not None and file.size > limit):
            raise InvalidRequest("Image reference exceeds upload limits.", code="reference_limit")
        data = await file.read(limit + 1)
        if len(data) > limit:
            raise InvalidRequest("Image reference exceeds upload limits.", code="reference_limit")
        total += len(data)
        items.append({"kind": "image", "role": str(roles[index]), "name": str(names[index]),
                      "source": data, "mime": file.content_type or ""})
    return _validate(items, True)


def input_signature(options: dict[str, Any], items: list[Source]) -> str:
    """Bind retry tokens to every field without persisting URLs, names or encoded inputs."""
    digest = hashlib.sha256(json.dumps(options, sort_keys=True, separators=(",", ":")).encode())
    for item in items:
        descriptor = {k: v for k, v in item.items() if k != "source"}
        source = item.get("source", b"")
        content = hashlib.sha256()
        if isinstance(source, str):
            for start in range(0, len(source), 65536):
                content.update(source[start:start + 65536].encode())
        else:
            content.update(source)
        digest.update(json.dumps([descriptor, content.hexdigest()], sort_keys=True).encode())
    return digest.hexdigest()

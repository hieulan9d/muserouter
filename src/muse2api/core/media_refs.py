"""Technical checks for V2 media, independent of narrower account/channel capabilities.

Nothing here is evidence of provider support or successful upload. The ordered
objects retain only file bytes and metadata; URLs and base64 stay out of receipts.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import io
import json
import math
import os
import subprocess
import tempfile
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from ..services.uploads import StoredUpload

from ..errors import InvalidRequest
from .media import MAX_VIDEO_BYTES, fetch_public_media

MediaKind = Literal["image", "video", "audio"]
MEDIA_VALIDATOR_VERSION = "v1"
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MAX_SECONDS = 60
MAX_TOTAL_SECONDS_PER_KIND = 120
_MAX_BYTES = {"image": MAX_IMAGE_BYTES, "video": MAX_VIDEO_BYTES, "audio": MAX_AUDIO_BYTES}
_MAX_FILES = {"image": 10, "video": 5, "audio": 5}
_MIME_ALIASES = {
    "audio/x-wav": "audio/wav", "audio/wave": "audio/wav", "audio/mp3": "audio/mpeg",
    "audio/x-m4a": "audio/mp4", "image/jpg": "image/jpeg",
}
_VIDEO_CODECS = {"h264", "hevc", "vp8", "vp9", "av1"}
_AUDIO_CODECS = {
    "aac", "mp3", "opus", "vorbis", "pcm_u8", "pcm_s16le", "pcm_s24le",
    "pcm_s32le", "pcm_f32le", "pcm_f64le",
}
# Bound concurrent decoder memory/CPU across uploads, even if a caller disconnects.
_DECODERS = threading.BoundedSemaphore(2)


@dataclass(frozen=True)
class MediaReference:
    data: bytes = field(repr=False)
    mime: str
    kind: MediaKind
    role: str
    name: str = field(repr=False)
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    sha256: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "sha256", hashlib.sha256(self.data).hexdigest())


def _invalid(reason: str) -> InvalidRequest:
    return InvalidRequest(reason, code="invalid_reference")


def _check_length(length: int, limit: int) -> None:
    if not 0 < length <= limit:
        raise _invalid("Empty file or Router media size limit exceeded.")


def _decode(source: str, limit: int) -> tuple[bytes, str]:
    """Decode bounded blocks; never materialize another full base64 string."""
    declared = ""
    start = 0
    if source.startswith("data:"):
        sep = source.find(",", 0, 128)
        if sep < 0 or not source[:sep].lower().endswith(";base64"):
            raise _invalid("Expected a base64-encoded media data URL.")
        declared = source[5:sep - len(";base64")]
        if ";" in declared or not declared:
            raise _invalid("Expected a media type in the data URL.")
        start = sep + 1
    length = len(source) - start
    _check_length(length, ((limit + 2) // 3) * 4)
    if length % 4 or source.find("=", start, len(source) - 2) >= 0:
        raise _invalid("Invalid reference encoding.")
    decoded = io.BytesIO()
    block_size = 256 * 1024
    try:
        for at in range(start, len(source), block_size):
            decoded.write(base64.b64decode(source[at:at + block_size], validate=True))
    except ValueError:
        raise _invalid("Invalid reference encoding.") from None
    _check_length(decoded.tell(), limit)
    return decoded.getvalue(), declared


async def _read(source: str | bytes, limit: int) -> tuple[bytes, str]:
    if isinstance(source, bytes):
        _check_length(len(source), limit)
        return source, ""
    if not isinstance(source, str) or not source:
        raise _invalid("Missing reference source.")
    if source[:8].lower().startswith(("http://", "https://")):
        return await fetch_public_media(source, limit)
    return await asyncio.to_thread(_decode, source, limit)


def inspect_image(data: bytes) -> dict[str, Any]:
    """Check container, dimensions and full pixel decode, without transcoding."""
    _check_length(len(data), MAX_IMAGE_BYTES)
    try:
        from PIL import Image
    except ImportError:
        # An older installation without Pillow should still start and serve legacy routes.
        raise InvalidRequest("Pillow is required for V2 image verification.",
                             code="media_probe_unavailable") from None
    with _DECODERS:
        try:
            formats = ("JPEG", "PNG", "WEBP")
            source = io.BytesIO(data)
            with Image.open(source, formats=formats) as image:
                width, height = image.size
                if (
                    min(width, height) < 1 or max(width, height) > 8192
                    or width * height > 24_000_000 or getattr(image, "is_animated", False)
                ):
                    raise _invalid("Expected a static image within the Router pixel limits.")
                mime = Image.MIME[image.format]
                image.verify()
            with Image.open(source, formats=formats) as image:
                image.load()
            return {"mime": mime, "width": width, "height": height}
        except InvalidRequest:
            raise
        except Exception:
            # PIL plugin errors can contain untrusted image metadata.
            raise _invalid("Expected a complete static PNG, JPEG or WebP image.") from None


def _container(data: bytes, kind: str) -> tuple[str, str]:
    """Force a known binary demuxer. Never feed an arbitrary playlist/URL to FFmpeg."""
    if data[4:8] == b"ftyp" and len(data) >= 16:
        if kind == "audio":
            return "mov", "audio/mp4"
        return "mov", "video/quicktime" if data[8:12] == b"qt  " else "video/mp4"
    if data.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in data[:256]:
        return "matroska", f"{kind}/webm"
    if kind == "audio":
        if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
            return "wav", "audio/wav"
        if data.startswith(b"OggS"):
            return "ogg", "audio/ogg"
        if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 255 and data[1] & 224 == 224):
            return "mp3", "audio/mpeg"
    raise _invalid("Media container does not match the reference type.")


def _tool(name: str) -> str:
    exe = f"{name}.exe" if os.name == "nt" else name
    # Source tree and protected Windows build: src|app/muse2api/core/... and bin/.
    bundled = Path(__file__).resolve().parents[3] / "bin" / exe
    if bundled.is_file():
        return str(bundled)
    for entry in os.get_exec_path():
        if os.path.isabs(entry) and (Path(entry) / exe).is_file():
            return str(Path(entry) / exe)
    raise InvalidRequest(f"{name} is required for V2 media verification.", code="media_probe_unavailable")


def _run(tool: str, args: list[str]) -> bytes:
    try:
        completed = subprocess.run(
            [_tool(tool), "-hide_banner", "-v", "error", *args],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=30, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return completed.stdout
    except (OSError, subprocess.SubprocessError):
        raise _invalid("Unable to decode media within Router verification limits.") from None


def _stream_info(probe: dict[str, Any], kind: str) -> dict[str, Any]:
    streams = probe["streams"]
    video = [s for s in streams if s["codec_type"] == "video"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    if (
        len(streams) != len(audio) + len(video)
        or len(video) != int(kind == "video") or len(audio) > 1
        or (kind == "audio" and not audio)
    ):
        raise _invalid("Unexpected number or type of media streams.")
    if audio and (
        audio[0]["codec_name"] not in _AUDIO_CODECS or not 1 <= int(audio[0]["channels"]) <= 8
        or not 8000 <= int(audio[0]["sample_rate"]) <= 192000
    ):
        raise _invalid("Unsupported audio encoding.")
    duration = float((video or audio)[0].get("duration") or probe["format"]["duration"])
    container_seconds = float(probe["format"].get("duration") or duration)
    if not 0 < duration <= MAX_SECONDS or not 0 < container_seconds <= MAX_SECONDS:
        raise _invalid("Media duration exceeds Router limits or is unavailable.")
    info = {"duration": duration, "audio": bool(audio), "container_duration": container_seconds}
    if video:
        v = video[0]
        width, height = int(v["width"]), int(v["height"])
        rate = v.get("avg_frame_rate")
        fps = float(Fraction(v["r_frame_rate"] if rate in (None, "0/0", "0/1") else rate))
        if (
            v["codec_name"] not in _VIDEO_CODECS or v["disposition"].get("attached_pic")
            or min(width, height) < 1 or max(width, height) > 8192 or width * height > 8_847_360
            or not 0 < fps <= 120
        ):
            raise _invalid("Unsupported video encoding, dimensions or frame rate.")
        info.update(width=width, height=height, fps=fps)
    return info


def _inspect_av(data: bytes, kind: str) -> dict[str, Any]:
    try:
        return _probe_file(data, kind)
    except OSError:
        raise InvalidRequest("Router media workspace unavailable.", code="media_probe_unavailable") from None


def _probe_file(data: bytes, kind: str) -> dict[str, Any]:
    _check_length(len(data), _MAX_BYTES[kind])
    demux, mime = _container(data, kind)
    with _DECODERS, tempfile.TemporaryDirectory(prefix="muse-check-") as tmp:
        path = Path(tmp) / "media"
        path.write_bytes(data)
        common = [
            "-protocol_whitelist", "file", "-max_alloc", "134217728", "-max_streams", "2",
            "-threads", "1", "-f", demux,
            *(["-enable_drefs", "0", "-use_absolute_path", "0"] if demux == "mov" else []),
            "-i", str(path),
        ]
        raw = _run("ffprobe", [
            "-of", "json", "-show_entries",
            "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,duration,"
            "channels,sample_rate:stream_disposition=attached_pic:format=duration", *common,
        ])
        try:
            info = _stream_info(json.loads(raw), kind)
        except (LookupError, TypeError, ValueError, ArithmeticError):
            raise _invalid("Incomplete media metadata.") from None
        # Verify actual decoding, not just headers. Map all accepted streams; no output file.
        progress = _run("ffmpeg", [
            "-nostdin", "-xerror", "-nostats", "-stats_period", "3600", "-progress", "pipe:1",
            *common, "-map", "0", "-threads", "1", "-t", str(MAX_SECONDS + 1),
            *(["-fps_mode", "passthrough"] if kind == "video" else []), "-f", "null", "-",
        ])
        end = dict(line.split(b"=", 1) for line in progress.splitlines() if b"=" in line)
        try:
            seconds = int(end[b"out_time_us"]) / 1_000_000
            if end.get(b"progress") != b"end" or not 0 < seconds <= MAX_SECONDS + 0.25:
                raise _invalid("Unable to verify the decoded media timeline.")
            if kind == "video":
                # An audio tail must never turn ten seconds of video into a 30-second success.
                frames = int(end[b"frame"])
                if frames <= 0 or not math.isclose(frames / info["fps"], info["duration"], abs_tol=0.25):
                    raise _invalid("Decoded frame count conflicts with declared video duration.")
            elif not math.isclose(seconds, info["duration"], abs_tol=0.25):
                raise _invalid("Decoded audio conflicts with declared duration.")
        except (KeyError, ValueError):
            raise _invalid("Unable to verify the decoded media timeline.") from None
        return {**info, "mime": mime}


async def inspect_video(data: bytes) -> dict[str, Any]:
    """Probe the actual video stream, not the audio tail or requested duration."""
    info = await asyncio.to_thread(_inspect_av, data, "video")
    info.pop("container_duration", None)
    return info


def reference_byte_limit(kind: str) -> int:
    try:
        return _MAX_BYTES[kind]
    except KeyError:
        raise _invalid("Loại tệp phải là image, video hoặc audio.") from None


async def _call_probe_cache(fn: Callable[..., Any], *args: Any) -> Any:
    if inspect.iscoroutinefunction(fn):
        return await fn(*args)
    return await asyncio.to_thread(fn, *args)


async def inspect_reference(
    data: bytes,
    kind: str,
    declared: str = "",
    *,
    probe_cache: Any | None = None,
    scope: str = "",
) -> dict[str, Any]:
    """Validate raw upload bytes once, with exactly the inline reference rules.

    When ``probe_cache`` is provided, only immutable probe metadata
    (``mime, size, width, height, duration, audio``) keyed by
    ``(scope, kind, sha256, MEDIA_VALIDATOR_VERSION)`` is reused. Permissions,
    quota, and availability are never cached.
    """
    _check_length(len(data), reference_byte_limit(kind))
    sha256: str | None = None
    if probe_cache is not None and hasattr(probe_cache, "get_probe"):
        sha256 = hashlib.sha256(data).hexdigest()
        try:
            cached = await _call_probe_cache(
                probe_cache.get_probe, scope, kind, sha256, MEDIA_VALIDATOR_VERSION,
            )
        except Exception:
            cached = None
        if isinstance(cached, dict) and cached.get("size") == len(data) and isinstance(cached.get("mime"), str):
            info: dict[str, Any] = {"mime": cached["mime"]}
            for key in ("width", "height", "duration", "audio"):
                if cached.get(key) is not None:
                    info[key] = cached[key]
            _check_mime(declared, info["mime"])
            return info
    if kind == "image":
        info = await asyncio.to_thread(inspect_image, data)
    else:
        info = await asyncio.to_thread(_inspect_av, data, kind)
        # Charge the complete reference, including a video file's audio tail.
        info["duration"] = max(info["duration"], info.pop("container_duration", 0))
    if probe_cache is not None and hasattr(probe_cache, "put_probe"):
        if sha256 is None:
            sha256 = hashlib.sha256(data).hexdigest()
        meta = {
            "mime": info["mime"],
            "size": len(data),
            "width": info.get("width"),
            "height": info.get("height"),
            "duration": info.get("duration"),
            "audio": info.get("audio"),
        }
        try:
            await _call_probe_cache(
                probe_cache.put_probe, scope, kind, sha256, MEDIA_VALIDATOR_VERSION, meta,
            )
        except Exception:
            pass
    _check_mime(declared, info["mime"])
    return info


def _check_mime(declared: str | bytes, actual: str) -> None:
    if not isinstance(declared, str):
        raise _invalid("Invalid declared media type.")
    mime = declared.partition(";")[0].strip().lower()
    if mime and mime != "application/octet-stream" and _MIME_ALIASES.get(mime, mime) != actual:
        raise _invalid("Declared media type does not match the file.")


async def load_references(
    items: list[dict[str, str | bytes]], *,
    resolve_upload: Callable[[str, str, int], Awaitable[StoredUpload]] | None = None,
    probe_cache: Any | None = None,
    scope: str = "",
) -> list[MediaReference]:
    """Resolve all references in wire order or reject the complete set, never truncate."""
    counts = dict.fromkeys(_MAX_FILES, 0)
    for item in items:
        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in counts:
            raise _invalid("Unknown reference kind.")
        counts[kind] += 1
        if counts[kind] > _MAX_FILES[kind]:
            raise _invalid(f"Too many {kind} references for this Router.")
    references: list[MediaReference] = []
    seen: set[str] = set()
    remaining = MAX_TOTAL_BYTES
    seconds: dict[str, float] = {"audio": 0, "video": 0}
    for item in items:
        kind, role, name = item["kind"], item["role"], item["name"]
        if kind not in ("image", "video", "audio") or not isinstance(role, str) or not isinstance(name, str):
            raise _invalid("Invalid reference metadata.")
        if remaining <= 0:
            raise _invalid("Combined reference size exceeds the Router limit.")
        limit = min(_MAX_BYTES[kind], remaining)
        if "file_id" in item:
            file_id = item["file_id"]
            if not isinstance(file_id, str) or resolve_upload is None or "source" in item:
                raise _invalid("Tham chiếu tệp tải lên không hợp lệ.")
            stored = await resolve_upload(file_id, kind, limit)
            data = stored.data
            info = stored.meta.public()
        else:
            data, declared = await _read(item["source"], limit)
            info = await inspect_reference(data, kind, declared, probe_cache=probe_cache, scope=scope)
        _check_length(len(data), limit)
        remaining -= len(data)
        if kind != "image":
            seconds[kind] += info["duration"]
            if seconds[kind] > MAX_TOTAL_SECONDS_PER_KIND:
                raise _invalid(f"Combined {kind} duration exceeds Router limits.")
        _check_mime(item.get("mime", ""), info["mime"])
        ref = MediaReference(data, info["mime"], kind, role, name,
                             info.get("duration"), info.get("width"), info.get("height"))
        if ref.sha256 in seen:
            raise InvalidRequest("Duplicate reference bytes.", code="duplicate_reference")
        references.append(ref)
        seen.add(ref.sha256)
    return references

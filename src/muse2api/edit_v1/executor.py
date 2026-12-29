"""R2 & R3: Strict Operation Validator, Structured Command Compiler, Media Verifier,
MockEditExecutor (staging/CI fixture), and MuseCloudEditExecutor (production-staged adapter).

Hard rules (ME-1.0 / R2 / R3):
- Only whitelisted structured operations are allowed; arbitrary shell or AI generation
  (image/video/music) is rejected with ``OPERATION_FORBIDDEN``.
- Output heights restricted to ``480`` (preview) and ``720``/``1080`` (export); 2K/4K
  rejected with ``UNSUPPORTED_OUTPUT``.
- Timestamps are in milliseconds (start inclusive, end exclusive).
- ``MuseCloudEditExecutor`` never auto-resubmits on lost ACK (raises ``PROVIDER_UNCERTAIN``),
  checks session/generation before upload, submit, and download, handles ``lazyVideo``
  lightbox, multi-video ``[data-hatch-video-wrapper]``, lazy audio cards, rejects WebP
  thumbnails masquerading as MP4, and supports bounded streaming >50 MiB without widening
  global ``MAX_VIDEO_BYTES``.
- Every output artifact is verified with ``ffprobe`` + SHA-256 + MIME/codec/duration/dimensions
  BEFORE marking a job ``succeeded``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import mimetypes
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from ..core.media_refs import _tool

if TYPE_CHECKING:
    from ..accounts.model import Account
    from ..drivers.browser.driver import BrowserDriver, Tab
    from .asr import LocalVietnameseASRWorker

ALLOWED_OPERATIONS: frozenset[str] = frozenset({
    "trim", "split", "concat", "crop", "resize", "overlay", "subtitle",
    "volume", "mix", "fade", "transition", "color", "preview", "export",
})
EXPORT_HEIGHTS: frozenset[int] = frozenset({720, 1080})
PREVIEW_HEIGHTS: frozenset[int] = frozenset({480})
ALLOWED_ASPECT_RATIOS: frozenset[str] = frozenset({"16:9", "9:16", "1:1", "4:3", "3:4"})

_FORBIDDEN_KEYWORDS_RE = re.compile(
    r"(?:https?://|ftp://|\bmicrosoft\.com\b|\$\(|`|;\s*rm\s+|\|\s*(?:ba)?sh\b|&&\s*rm\s+|"
    r"\b(?:generate\s+(?:(?:a|an|new|ai)\s+)*(?:video|image|music|song|scene)|"
    r"generate_(?:video|image|music|audio)|"
    r"text[- ]to[- ](?:video|image|music|audio)|muse[- ](?:video|image)|media\.generate_|"
    r"tạo\s+(?:cảnh|video|ảnh|nhạc)\s*ai|sinh\s+(?:video|ảnh|nhạc)\s*ai|"
    r"rm\s+-rf|curl\s+|wget\s+|bash\s+-c|sh\s+-c|powershell\s+)\b)",
    re.IGNORECASE,
)

# Dedicated Edit streaming limit (>50 MiB allowed per Edit stream without widening global MAX_VIDEO_BYTES)
EDIT_STREAM_MAX_BYTES = 250 * 1024 * 1024  # 250 MiB


class EditExecutionError(RuntimeError):
    """Structured execution error aligned with ME-1.0 stable error codes."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        uncertain: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.uncertain = uncertain
        self.details = details or {}


@dataclass(frozen=True)
class VerifiedArtifact:
    asset_id: str
    kind: Literal["video", "audio", "image", "subtitle"]
    path: Path
    mime: str
    size_bytes: int
    sha256: str
    duration_ms: int | None = None
    width: int | None = None
    height: int | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    fps: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "kind": self.kind,
            "mime": self.mime,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "duration_ms": self.duration_ms,
            "width": self.width,
            "height": self.height,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "fps": self.fps,
        }


@dataclass
class EditJobContext:
    job_id: str
    customer_ref: str
    account_ref: str
    lease_ref: str
    generation: int
    project_id: str
    thread_url: str | None
    operations: list[dict[str, Any]]
    output: dict[str, Any]
    asset_paths: dict[str, Path]  # asset_id -> verified local path
    output_dir: Path
    context_payload: dict[str, Any] | None = None
    # Callback checked before upload, before submit, and before download/persist.
    # Must raise EditExecutionError(LEASE_EXPIRED / BINDING_MISMATCH) if lease expired or generation drifted.
    assert_lease_valid: Callable[[], None] = field(default=lambda: None)
    # Optional real Muse Account object when running on MuseCloudEditExecutor
    muse_account: Account | None = None


@dataclass
class EditExecutionResult:
    outputs: list[VerifiedArtifact]
    thread_url: str | None = None
    provider_mode: Literal["mock", "muse_cloud"] = "mock"
    cancel_confirmed: bool = False
    diagnostics: dict[str, Any] = field(default_factory=dict)


def _check_text_safe(text: str, field_name: str) -> None:
    if not isinstance(text, str):
        raise EditExecutionError("INVALID_REQUEST", f"Trường '{field_name}' phải là chuỗi.")
    if len(text) > 500 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text):
        raise EditExecutionError("INVALID_REQUEST", f"Trường '{field_name}' chứa ký tự không hợp lệ.")
    if _FORBIDDEN_KEYWORDS_RE.search(text):
        raise EditExecutionError(
            "OPERATION_FORBIDDEN",
            f"Từ chối nội dung yêu cầu tạo sinh AI hoặc lệnh hệ thống trong '{field_name}'.",
            http_status=403,
        )


def validate_operations(
    operations: list[dict[str, Any]],
    output: dict[str, Any],
    owned_asset_ids: set[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Validate ME-1.0 structured operations and output spec before execution."""
    if not isinstance(operations, list) or not operations or len(operations) > 32:
        raise EditExecutionError("INVALID_REQUEST", "Danh sách operations phải có từ 1 đến 32 bước.")
    if not isinstance(output, dict):
        raise EditExecutionError("INVALID_REQUEST", "Thiếu thông số output.")

    mode = str(output.get("mode") or "export").lower()
    if mode not in ("preview", "export"):
        raise EditExecutionError("UNSUPPORTED_OUTPUT", f"Chế độ output '{mode}' không được hỗ trợ.")
    height = output.get("height_class")
    if height is not None:
        if type(height) is not int:
            raise EditExecutionError("UNSUPPORTED_OUTPUT", "height_class phải là số nguyên.")
        allowed_h = PREVIEW_HEIGHTS if mode == "preview" else EXPORT_HEIGHTS
        if height not in allowed_h:
            raise EditExecutionError(
                "UNSUPPORTED_OUTPUT",
                f"Độ phân giải {height}p không được hỗ trợ cho chế độ {mode} (chỉ hỗ trợ {sorted(allowed_h)}).",
            )
    aspect = output.get("aspect_ratio")
    if aspect is not None and str(aspect) not in ALLOWED_ASPECT_RATIOS:
        raise EditExecutionError("UNSUPPORTED_OUTPUT", f"Tỷ lệ khung hình '{aspect}' không được hỗ trợ.")

    validated: list[dict[str, Any]] = []
    for idx, op in enumerate(operations):
        if not isinstance(op, dict):
            raise EditExecutionError("INVALID_REQUEST", f"Operation #{idx} không hợp lệ.")
        op_type = str(op.get("type") or "").strip().lower()
        if op_type not in ALLOWED_OPERATIONS:
            raise EditExecutionError(
                "OPERATION_FORBIDDEN",
                f"Thao tác '{op_type or 'unknown'}' không nằm trong danh sách Edit được phép.",
                http_status=403,
            )
        # Reject any hidden shell/command/prompt/skill mutation keys
        for forbidden_key in (
            "shell", "cmd", "command", "script", "bash", "ai_prompt", "generate", "model",
            "skill_override", "install_skill", "update_skill", "delete_skill",
            "custom_skill", "system_prompt_override", "admin_skill_override",
        ):
            if forbidden_key in op:
                raise EditExecutionError(
                    "OPERATION_FORBIDDEN",
                    f"Tham số '{forbidden_key}' bị cấm trong lệnh Edit có cấu trúc.",
                    http_status=403,
                )

        # Verify asset ownership on all referenced asset_id / asset_ids
        referenced: list[str] = []
        if "asset_id" in op and op["asset_id"] is not None:
            referenced.append(str(op["asset_id"]))
        if "asset_ids" in op and op["asset_ids"] is not None:
            if not isinstance(op["asset_ids"], list) or not op["asset_ids"]:
                raise EditExecutionError("INVALID_REQUEST", f"Operation #{idx} ({op_type}) cần danh sách asset_ids.")
            referenced.extend(str(a) for a in op["asset_ids"])
        for aid in referenced:
            if aid not in owned_asset_ids:
                raise EditExecutionError(
                    "BINDING_MISMATCH",
                    f"Asset '{aid}' không thuộc quyền sở hữu của khách/dự án hiện tại.",
                    http_status=403,
                )

        # Validate ms timestamps (start inclusive, end exclusive)
        if op_type in ("trim", "split", "fade", "preview"):
            start_ms = op.get("start_ms")
            end_ms = op.get("end_ms")
            if start_ms is not None and (type(start_ms) is not int or start_ms < 0):
                raise EditExecutionError("INVALID_REQUEST", f"Operation #{idx}: start_ms phải là số nguyên >= 0.")
            if end_ms is not None and (type(end_ms) is not int or end_ms <= (start_ms or 0)):
                raise EditExecutionError("INVALID_REQUEST", f"Operation #{idx}: end_ms phải lớn hơn start_ms.")
            if op_type == "trim" and (start_ms is None or end_ms is None):
                raise EditExecutionError("INVALID_REQUEST", f"Operation #{idx} (trim) cần cả start_ms và end_ms.")

        if op_type == "concat":
            ids = op.get("asset_ids")
            if not isinstance(ids, list) or len(ids) < 2:
                raise EditExecutionError("INVALID_REQUEST", f"Operation #{idx} (concat) cần ít nhất 2 asset_ids.")

        if op_type == "volume":
            gain = op.get("gain", op.get("volume"))
            if gain is None or not isinstance(gain, (int, float)) or not 0.0 <= float(gain) <= 4.0:
                raise EditExecutionError("INVALID_REQUEST", f"Operation #{idx} (volume) cần gain trong [0.0, 4.0].")

        if op_type == "overlay":
            if "text" in op and op["text"] is not None:
                _check_text_safe(str(op["text"]), "overlay.text")
            elif not op.get("asset_id"):
                raise EditExecutionError("INVALID_REQUEST", f"Operation #{idx} (overlay) cần asset_id hoặc text.")

        if op_type == "subtitle":
            if op.get("srt_text") is not None:
                _check_text_safe(str(op["srt_text"]), "subtitle.srt_text")
            if op.get("external_provider"):
                raise EditExecutionError(
                    "OPERATION_FORBIDDEN",
                    "Không được phép gọi dịch vụ ASR bên ngoài.",
                    http_status=403,
                )

        if op_type == "resize":
            rh = op.get("height")
            if rh is not None and (type(rh) is not int or rh > 1080 or rh < 144):
                raise EditExecutionError("UNSUPPORTED_OUTPUT", f"Resize height={rh} vượt giới hạn Edit V1 (tối đa 1080p).")

        validated.append(dict(op))
    return validated, dict(output)


def verify_media_file(
    path: Path,
    *,
    asset_id: str,
    expected_kind: Literal["video", "audio", "image", "subtitle"],
    max_bytes: int = EDIT_STREAM_MAX_BYTES,
) -> VerifiedArtifact:
    """R3: Verify actual output file via ffprobe + SHA-256 BEFORE marking job succeeded.
    Rejects empty files, oversized files, and WebP thumbnails masquerading as MP4.
    """
    if not path.is_file():
        raise EditExecutionError("PROVIDER_UNCERTAIN", f"Không tìm thấy tệp đầu ra '{path.name}'.", http_status=502, uncertain=True)
    size = path.stat().st_size
    if not 0 < size <= max_bytes:
        raise EditExecutionError("PROVIDER_UNCERTAIN", f"Tệp đầu ra '{path.name}' rỗng hoặc vượt giới hạn {max_bytes} bytes.", http_status=502)

    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    sha256 = digest.hexdigest()

    if expected_kind == "subtitle":
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            raise EditExecutionError("PROVIDER_UNCERTAIN", "Tệp phụ đề SRT rỗng.", http_status=502)
        return VerifiedArtifact(
            asset_id=asset_id, kind="subtitle", path=path,
            mime="application/x-subrip; charset=utf-8", size_bytes=size, sha256=sha256,
        )

    ffprobe = _tool("ffprobe")
    res = subprocess.run(
        [ffprobe, "-hide_banner", "-v", "error", "-of", "json", "-show_format", "-show_streams", str(path)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=30, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode != 0:
        raise EditExecutionError("PROVIDER_UNCERTAIN", f"ffprobe không mở được tệp '{path.name}'.", http_status=502)
    probe = json.loads(res.stdout)
    fmt = (probe.get("format") or {}).get("format_name", "")
    streams = probe.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if expected_kind == "video":
        # Explicitly reject WebP/JPEG/PNG thumbnails masquerading as MP4!
        if v is None or v.get("codec_name") in ("webp", "png", "mjpeg", "gif") or "webp" in fmt:
            raise EditExecutionError(
                "PROVIDER_UNCERTAIN",
                f"Tệp '{path.name}' là ảnh thumbnail ({v.get('codec_name') if v else fmt}), không phải video MP4 hợp lệ.",
                http_status=502,
            )
        dur_s = float((probe.get("format") or {}).get("duration") or v.get("duration") or 0)
        if dur_s <= 0:
            raise EditExecutionError("PROVIDER_UNCERTAIN", "Video đầu ra có thời lượng 0 giây.", http_status=502)
        return VerifiedArtifact(
            asset_id=asset_id,
            kind="video",
            path=path,
            mime="video/mp4",
            size_bytes=size,
            sha256=sha256,
            duration_ms=int(round(dur_s * 1000)),
            width=int(v["width"]),
            height=int(v["height"]),
            video_codec=str(v.get("codec_name") or ""),
            audio_codec=str(a.get("codec_name")) if a else None,
            fps=str(v.get("r_frame_rate") or ""),
        )

    if expected_kind == "audio":
        if a is None:
            raise EditExecutionError("PROVIDER_UNCERTAIN", "Tệp audio đầu ra không có luồng âm thanh.", http_status=502)
        dur_s = float((probe.get("format") or {}).get("duration") or a.get("duration") or 0)
        mime, _ = mimetypes.guess_type(str(path))
        return VerifiedArtifact(
            asset_id=asset_id,
            kind="audio",
            path=path,
            mime=mime or "audio/mpeg",
            size_bytes=size,
            sha256=sha256,
            duration_ms=int(round(dur_s * 1000)),
            audio_codec=str(a.get("codec_name") or ""),
        )

    # image
    if v is None:
        raise EditExecutionError("PROVIDER_UNCERTAIN", "Tệp ảnh đầu ra không hợp lệ.", http_status=502)
    mime = "image/webp" if v.get("codec_name") == "webp" else "image/png"
    return VerifiedArtifact(
        asset_id=asset_id,
        kind="image",
        path=path,
        mime=mime,
        size_bytes=size,
        sha256=sha256,
        width=int(v["width"]),
        height=int(v["height"]),
        video_codec=str(v.get("codec_name") or ""),
    )


class EditExecutor(Protocol):
    mode: Literal["mock", "muse_cloud"]
    cancel_supported: bool

    async def execute(self, ctx: EditJobContext) -> EditExecutionResult: ...
    async def cancel(self, job_id: str) -> bool: ...
    async def reset_and_verify_clean(self, account: Any) -> tuple[bool, dict[str, Any]]: ...


class MockEditExecutor:
    """Deterministic staging/CI fixture executor (clearly labeled ``mode="mock"``).

    Uses local FFmpeg ONLY for mock/staging acceptance tests so real MP4/SRT/PNG
    files can be verified with ``ffprobe`` & SHA-256 without touching real Muse quota.
    Supports fault-injection hooks for ACK-loss, expiry mid-job, slow jobs, and >50 MiB streams.
    """

    mode: Literal["mock", "muse_cloud"] = "mock"
    cancel_supported: bool = True

    def __init__(self, *, asr_worker: LocalVietnameseASRWorker | None = None) -> None:
        self.asr_worker = asr_worker
        self._cancelled: set[str] = set()
        # Fault-injection hooks for automated acceptance tests
        self.inject_ack_loss: bool = False
        self.inject_delay_s: float = 0.0
        self.inject_fail_after_check: Callable[[EditJobContext], None] | None = None
        self.inject_large_file_bytes: int = 0  # e.g., 55 * 1024 * 1024 for >50 MiB fixture

    async def cancel(self, job_id: str) -> bool:
        self._cancelled.add(job_id)
        return True

    async def reset_and_verify_clean(self, account: Any) -> tuple[bool, dict[str, Any]]:
        account_ref = str(getattr(account, "id", account))
        return True, {
            "mode": "mock",
            "account_ref": account_ref,
            "sidebar_threads": 0,
            "vm_media_library_gone": True,
            "memory_clean": True,
            "verified_at": int(time.time()),
        }

    @staticmethod
    def _run_ffmpeg(args: list[str]) -> None:
        ffmpeg = _tool("ffmpeg")
        res = subprocess.run(
            [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y", *args],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=120, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode != 0:
            err = res.stderr.decode("utf-8", "replace")[:300]
            raise EditExecutionError("PROVIDER_UNCERTAIN", f"Mock FFmpeg pipeline lỗi: {err}", http_status=500)

    def _run_pipeline_sync(self, ctx: EditJobContext, srt_content: str | None) -> list[VerifiedArtifact]:
        ctx.output_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="muse-edit-mock-") as tmp_str:
            tmp = Path(tmp_str)
            current_video: Path | None = None
            outputs: list[VerifiedArtifact] = []

            # Pick initial video if first op does not specify concat
            for op in ctx.operations:
                if op["type"] == "concat":
                    paths = [ctx.asset_paths[aid] for aid in op["asset_ids"]]
                    lst = tmp / "concat.txt"
                    lst.write_text(
                        "\n".join(f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in paths),
                        encoding="utf-8",
                    )
                    nxt = tmp / "step_concat.mp4"
                    self._run_ffmpeg([
                        "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(nxt),
                    ])
                    current_video = nxt
                else:
                    if current_video is None:
                        aid = op.get("asset_id") or next(
                            (k for k, p in ctx.asset_paths.items() if p.suffix.lower() in (".mp4", ".mov", ".webm")),
                            None,
                        )
                        if aid is not None:
                            current_video = ctx.asset_paths[str(aid)]

                    op_type = op["type"]
                    if op_type == "trim" and current_video is not None:
                        start_s = op["start_ms"] / 1000.0
                        dur_s = (op["end_ms"] - op["start_ms"]) / 1000.0
                        nxt = tmp / f"step_trim_{int(op['start_ms'])}_{int(op['end_ms'])}.mp4"
                        self._run_ffmpeg([
                            "-ss", f"{start_s:.3f}", "-i", str(current_video), "-t", f"{dur_s:.3f}",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(nxt),
                        ])
                        current_video = nxt
                    elif op_type == "volume" and current_video is not None:
                        gain = float(op.get("gain", op.get("volume", 1.0)))
                        nxt = tmp / "step_vol.mp4"
                        self._run_ffmpeg([
                            "-i", str(current_video),
                            "-c:v", "copy", "-af", f"volume={gain:.3f}",
                            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(nxt),
                        ])
                        current_video = nxt
                    elif op_type == "overlay" and current_video is not None:
                        if op.get("asset_id"):
                            logo = ctx.asset_paths[str(op["asset_id"])]
                            x = int(op.get("x", 20))
                            y = int(op.get("y", 20))
                            nxt = tmp / "step_overlay.mp4"
                            self._run_ffmpeg([
                                "-i", str(current_video), "-i", str(logo),
                                "-filter_complex", f"[0:v][1:v]overlay={x}:{y}[v]",
                                "-map", "[v]", "-map", "0:a?",
                                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                                "-c:a", "copy", "-movflags", "+faststart", str(nxt),
                            ])
                            current_video = nxt
                    elif op_type == "subtitle" and current_video is not None and srt_content:
                        srt_out = ctx.output_dir / f"{ctx.job_id}_sub.srt"
                        srt_out.write_text(srt_content, encoding="utf-8")
                        outputs.append(verify_media_file(srt_out, asset_id=f"out_{ctx.job_id}_srt", expected_kind="subtitle"))

            # Final output scaling (480p preview / 720p / 1080p export)
            if current_video is None:
                raise EditExecutionError("INVALID_REQUEST", "Không có video nguồn nào để xuất.")

            mode = str(ctx.output.get("mode") or "export").lower()
            height = int(ctx.output.get("height_class") or (480 if mode == "preview" else 1080))
            aspect = str(ctx.output.get("aspect_ratio") or "16:9")
            w_map = {
                ("16:9", 480): (854, 480), ("16:9", 720): (1280, 720), ("16:9", 1080): (1920, 1080),
                ("9:16", 480): (270, 480), ("9:16", 720): (720, 1280), ("9:16", 1080): (1080, 1920),
                ("1:1", 480): (480, 480), ("1:1", 720): (720, 720), ("1:1", 1080): (1080, 1080),
                ("4:3", 480): (640, 480), ("4:3", 720): (960, 720), ("4:3", 1080): (1440, 1080),
                ("3:4", 480): (360, 480), ("3:4", 720): (540, 720), ("3:4", 1080): (810, 1080),
            }
            tw, th = w_map.get((aspect, height), (1280, 720))
            final_path = ctx.output_dir / f"{ctx.job_id}_{mode}_{height}p.mp4"
            vf = f"scale={tw}:{th}:force_original_aspect_ratio=decrease,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black"
            self._run_ffmpeg([
                "-i", str(current_video),
                "-vf", vf,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(final_path),
            ])

            # Optional >50 MiB fixture padding (appends valid MP4 free atom so ffprobe still parses cleanly!)
            if self.inject_large_file_bytes > final_path.stat().st_size:
                pad_needed = self.inject_large_file_bytes - final_path.stat().st_size
                if pad_needed >= 8:
                    with final_path.open("ab") as fh:
                        fh.write(pad_needed.to_bytes(4, "big") + b"free")
                        remaining = pad_needed - 8
                        chunk = b"\x00" * (1024 * 1024)
                        while remaining > 0:
                            take = min(remaining, len(chunk))
                            fh.write(chunk[:take])
                            remaining -= take

            outputs.insert(0, verify_media_file(final_path, asset_id=f"out_{ctx.job_id}_video", expected_kind="video"))
            return outputs

    async def execute(self, ctx: EditJobContext) -> EditExecutionResult:
        # 1. Pre-upload / pre-submit lease & generation check
        ctx.assert_lease_valid()
        validate_operations(ctx.operations, ctx.output, set(ctx.asset_paths))

        if self.inject_delay_s > 0:
            await asyncio.sleep(self.inject_delay_s)

        if ctx.job_id in self._cancelled:
            return EditExecutionResult(outputs=[], thread_url=ctx.thread_url, provider_mode="mock", cancel_confirmed=True)

        if self.inject_ack_loss:
            raise EditExecutionError(
                "PROVIDER_UNCERTAIN",
                "Mất phản hồi ACK từ upstream sau khi gửi lệnh (mô phỏng). Không tự gửi lại.",
                http_status=504,
                uncertain=True,
            )

        if self.inject_fail_after_check is not None:
            self.inject_fail_after_check(ctx)

        # Optional local ASR if subtitle op requests auto_asr
        srt_content: str | None = None
        for op in ctx.operations:
            if op["type"] == "subtitle":
                if op.get("srt_text"):
                    srt_content = str(op["srt_text"])
                elif op.get("auto_asr"):
                    if self.asr_worker is None:
                        raise EditExecutionError("ASR_UNAVAILABLE", "Worker ASR cục bộ chưa được cấu hình.", http_status=503)
                    from .asr import ASRError

                    src_aid = str(op.get("asset_id") or next(iter(ctx.asset_paths)))
                    try:
                        srt_content, _ = await self.asr_worker.transcribe_to_srt(ctx.asset_paths[src_aid])
                    except ASRError as exc:
                        raise EditExecutionError(exc.code, exc.message, http_status=503) from None

        outputs = await asyncio.to_thread(self._run_pipeline_sync, ctx, srt_content)

        # 2. Pre-result lease & generation check (catches expiry mid-job!)
        ctx.assert_lease_valid()
        return EditExecutionResult(
            outputs=outputs,
            thread_url=ctx.thread_url or f"mock://thread/{ctx.project_id}",
            provider_mode="mock",
            cancel_confirmed=False,
            diagnostics={"mock_fixture": True},
        )


# ---------------------------------------------------------------------------
# R2 & R3: MuseCloudEditExecutor (Production-staged BrowserDriver adapter)
# ---------------------------------------------------------------------------

# Inspect all attachments in the last turn, including multi-video wrappers and lazy audio cards.
EDIT_ATTACHMENTS_JS = r"""(() => {
  const atts = [...document.querySelectorAll('[data-testid^="hatch-chat-attachment-presentation-"]')];
  return atts.map((a, idx) => {
    const tid = a.getAttribute('data-testid') || '';
    const wrappers = [...a.querySelectorAll('[data-hatch-video-wrapper]')];
    const videos = [...a.querySelectorAll('video')].map(v => v.currentSrc || v.src || '').filter(Boolean);
    const audios = [...a.querySelectorAll('audio')].map(au => au.currentSrc || au.src || '').filter(Boolean);
    const imgs = [...a.querySelectorAll('img')].map(i => i.currentSrc || i.src || '').filter(Boolean);
    return {
      idx,
      tid,
      videoWrapperCount: wrappers.length,
      videos,
      audios,
      imgs,
      isVideoCard: tid.includes('video') || wrappers.length > 0 || videos.length > 0,
      isAudioCard: tid.includes('audio') || audios.length > 0,
    };
  });
})()"""


def _click_video_wrapper_js(att_idx: int, wrapper_idx: int) -> str:
    return f"""(() => {{
  const a = document.querySelectorAll('[data-testid^="hatch-chat-attachment-presentation-"]')[{int(att_idx)}];
  if (!a) return false;
  const wrappers = [...a.querySelectorAll('[data-hatch-video-wrapper]')];
  const btn = wrappers[{int(wrapper_idx)}] || a.querySelector('[role=button]') || a;
  if (!btn) return false;
  btn.click();
  return true;
}})()"""


def _click_audio_card_js(att_idx: int) -> str:
    return f"""(() => {{
  const a = document.querySelectorAll('[data-testid^="hatch-chat-attachment-presentation-"]')[{int(att_idx)}];
  if (!a) return null;
  const btn = a.querySelector('button,[role=button]') || a;
  btn.click();
  const au = a.querySelector('audio');
  return au ? (au.currentSrc || au.src || '') : '';
}})()"""


def _stream_download_js(url: str, max_bytes: int = EDIT_STREAM_MAX_BYTES) -> str:
    """Bounded in-page streaming fetch supporting >50 MiB without widening global MAX_VIDEO_BYTES."""
    return f"""(async () => {{
  try {{
    const r = await fetch({json.dumps(url)}, {{credentials: 'include'}});
    if (!r.ok || !r.body) return {{ok: false, status: r.status}};
    const cl = Number(r.headers.get('content-length') || 0);
    if (cl > {int(max_bytes)}) {{ await r.body.cancel(); return {{ok: false, err: 'too-large', size: cl}}; }}
    const reader = r.body.getReader(), parts = [];
    let size = 0, carry = '';
    while (true) {{
      const {{done, value}} = await reader.read();
      if (done) break;
      size += value.length;
      if (size > {int(max_bytes)}) {{ await reader.cancel(); return {{ok: false, err: 'too-large', size}}; }}
      for (let i = 0; i < value.length; i += 24576) {{
        const s = carry + String.fromCharCode.apply(null, value.subarray(i, i + 24576));
        const cut = s.length - s.length % 3;
        parts.push(btoa(s.slice(0, cut)));
        carry = s.slice(cut);
      }}
    }}
    if (carry) parts.push(btoa(carry));
    const mime = (r.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
    return {{ok: size > 0, size, mime, b64: parts.join('')}};
  }} catch (e) {{
    return {{ok: false, err: String(e)}};
  }}
}})()"""


_AI_GEN_DOM_RE = re.compile(
    r"\b(?:media\.generate_(?:video|image|audio|music)|muse-video-2|muse-image-2|generated\s+ai\s+(?:video|image|music))\b",
    re.IGNORECASE,
)


def detect_mime_from_bytes(path: Path) -> str:
    """Detect real MIME type from magic bytes (works for SHA-256 blob paths without extensions)."""
    head = path.read_bytes()[:32]
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video/quicktime" if head[8:12] == b"qt  " else "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"


def compile_structured_edit_prompt(
    operations: list[dict[str, Any]],
    output: dict[str, Any],
    context_payload: dict[str, Any] | None = None,
    *,
    attached_files_map: dict[str, str] | None = None,
    reused_asset_ids: list[str] | None = None,
) -> str:
    """Compile validated structured ME-1.0 operations into a strict FFmpeg-only instruction.
    Never passes raw user shell commands or AI generation instructions.
    """
    mode = str(output.get("mode") or "export").lower()
    height = int(output.get("height_class") or (480 if mode == "preview" else 1080))
    aspect = str(output.get("aspect_ratio") or "16:9")
    w_map = {
        ("16:9", 480): (854, 480), ("16:9", 720): (1280, 720), ("16:9", 1080): (1920, 1080),
        ("9:16", 480): (270, 480), ("9:16", 720): (720, 1280), ("9:16", 1080): (1080, 1920),
        ("1:1", 480): (480, 480), ("1:1", 720): (720, 720), ("1:1", 1080): (1080, 1080),
        ("4:3", 480): (640, 480), ("4:3", 720): (960, 720), ("4:3", 1080): (1440, 1080),
        ("3:4", 480): (360, 480), ("3:4", 720): (540, 720), ("3:4", 1080): (810, 1080),
    }
    tw, th = w_map.get((aspect, height), (1280, 720))

    plan: dict[str, Any] = {
        "mode": mode,
        "height_class": height,
        "target_resolution": f"{tw}x{th}",
        "aspect_ratio": aspect,
        "operations": operations,
    }
    if attached_files_map:
        plan["attached_files_this_turn"] = attached_files_map
    if reused_asset_ids:
        plan["already_in_workspace_from_earlier_turn"] = reused_asset_ids

    header = (
        "STRICT VIDEO EDITING MODE (FFmpeg ONLY — NO AI GENERATION):\n"
        "- ONLY use the source files attached in this turn or already stored in this project workspace.\n"
        "- NEVER generate AI video, AI images, or AI music. NEVER call any external web or ASR service.\n"
        f"- Execute the structured Edit Plan below deterministically using FFmpeg (output target: {tw}x{th}, H.264/AAC MP4).\n"
        "- For any `subtitle` operation containing `srt_text`, write that exact UTF-8 SRT text to a local `.srt` file "
        "and burn it into the video using FFmpeg subtitles filter with `FontName=Noto Sans` (white text, black outline).\n"
        "- Attach the final MP4 output file directly in this chat so it can be downloaded.\n"
    )
    if context_payload:
        header += f"- Project style/context metadata (non-executable JSON): {json.dumps(context_payload, ensure_ascii=False)[:1200]}\n"
    return header + "\nEdit Plan JSON:\n```json\n" + json.dumps(plan, ensure_ascii=False, indent=2) + "\n```"


class MuseCloudEditExecutor:
    """R2 & R3 production-staged executor backed by Muse AI Cloud VM via BrowserDriver."""

    mode: Literal["mock", "muse_cloud"] = "muse_cloud"
    cancel_supported: bool = False  # Only report cancelled when explicitly confirmed

    def __init__(
        self,
        driver: BrowserDriver,
        *,
        asr_worker: LocalVietnameseASRWorker | None = None,
        upload_timeout_s: float = 180.0,
        process_timeout_s: float = 360.0,
        download_timeout_s: float = 240.0,
        max_download_bytes: int = EDIT_STREAM_MAX_BYTES,
    ) -> None:
        self.driver = driver
        self.asr_worker = asr_worker
        self.upload_timeout_s = upload_timeout_s
        self.process_timeout_s = process_timeout_s
        self.download_timeout_s = download_timeout_s
        self.max_download_bytes = max_download_bytes
        # Track asset_ids already uploaded into a given project/thread so follow-up turns reuse workspace files.
        self._uploaded_assets: dict[str, set[str]] = {}

    async def cancel(self, job_id: str) -> bool:  # noqa: ARG002
        # Never fake a successful cancellation on Muse Cloud without confirmed stop.
        return False

    async def reset_and_verify_clean(self, account: Any) -> tuple[bool, dict[str, Any]]:
        """Execute verified Muse AI `Settings -> Data controls -> Reset Muse` flow and confirm wipe."""
        from ..drivers.browser import dom

        if account is None or not hasattr(account, "id"):
            return False, {"mode": "muse_cloud", "error": "missing_muse_account"}

        proof: dict[str, Any] = {
            "mode": "muse_cloud",
            "account_ref": str(account.id),
            "steps": [],
            "verified_at": int(time.time()),
        }
        try:
            # 1. Guarantee full Settings hydration (proven requirement from live probe)
            q_ok = False
            for _ in range(3):
                self.driver.forget_quota(account.id)
                q = await self.driver.quota(account)
                if isinstance(q, dict) and q.get("found"):
                    q_ok = True
                    break
                await asyncio.sleep(2.5)
            proof["steps"].append({"step": "hydrate_settings", "ok": q_ok})
            if not q_ok:
                return False, {**proof, "error": "settings_not_hydrated"}

            tab = await self.driver._checkout(account)
            try:
                await self.driver._escape(tab)
                await self.driver._click_js(tab, dom.QUOTA_SETTINGS_ENTRY)
                await self.driver._click_js(tab, dom.QUOTA_MENU_ITEM)
                for _ in range(20):
                    await asyncio.sleep(0.5)
                    txt = await tab.session.evaluate(dom.QUOTA_DIALOG_TEXT, timeout=5.0) or ""
                    if "used" in txt.lower() or "plan" in txt.lower():
                        break

                # 2. Switch to Data controls
                r_dc = await tab.session.evaluate("""(async () => {
                  const vis = e => e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
                  const dlg = [...document.querySelectorAll('[role=dialog],[aria-modal=true]')].find(vis);
                  if (!dlg) return {ok: false};
                  const b = [...dlg.querySelectorAll('button')].find(x => /data control/i.test(x.innerText || ''));
                  if (!b) return {ok: false};
                  b.click();
                  for (let i = 0; i < 20; i++) {
                    await new Promise(r => setTimeout(r, 300));
                    if ((dlg.innerText || '').includes('Reset Muse')) return {ok: true};
                  }
                  return {ok: false};
                })()""", await_promise=True, timeout=12.0)
                proof["steps"].append({"step": "open_data_controls", "res": r_dc})
                if not (isinstance(r_dc, dict) and r_dc.get("ok")):
                    return False, {**proof, "error": "data_controls_failed"}

                # 3. Click Reset Muse row
                r_row = await tab.session.evaluate("""(async () => {
                  const vis = e => e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
                  const dlg = [...document.querySelectorAll('[role=dialog],[aria-modal=true]')].find(vis);
                  if (!dlg) return {ok: false};
                  const els = [...dlg.querySelectorAll('*')].filter(e => (e.innerText || '').trim() === 'Reset Muse');
                  const leaf = els[els.length - 1];
                  if (!leaf) return {ok: false};
                  const row = leaf.closest('button,[role=button],a,[tabindex]') || leaf.parentElement || leaf;
                  row.scrollIntoView({block: 'center'});
                  row.click();
                  await new Promise(r => setTimeout(r, 1200));
                  const dlgs = [...document.querySelectorAll('[role=dialog],[role=alertdialog],[aria-modal=true]')].filter(vis);
                  return {ok: dlgs.length >= 2};
                })()""", await_promise=True, timeout=10.0)
                proof["steps"].append({"step": "click_reset_muse", "res": r_row})
                if not (isinstance(r_row, dict) and r_row.get("ok")):
                    return False, {**proof, "error": "reset_dialog_not_opened"}

                # 4. Fill Agent name & confirm Reset
                r_conf = await tab.session.evaluate("""(async () => {
                  const vis = e => e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
                  const dlgs = [...document.querySelectorAll('[role=dialog],[role=alertdialog],[aria-modal=true]')].filter(vis);
                  const top = dlgs[dlgs.length - 1];
                  if (!top) return {ok: false};
                  const inp = [...top.querySelectorAll('input')].find(vis);
                  const getBtn = () => [...top.querySelectorAll('button,[role=button]')].filter(vis)
                    .find(e => /^(reset muse|reset|confirm)$/i.test((e.innerText || '').trim()));
                  const setVal = (el, val) => {
                    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                    setter.call(el, val);
                    el.dispatchEvent(new Event('input', {bubbles: true}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                  };
                  let matched = null;
                  if (inp) {
                    for (const w of ['Muse', 'muse', 'Hatch']) {
                      setVal(inp, w);
                      await new Promise(r => setTimeout(r, 250));
                      const b = getBtn();
                      if (b && !b.disabled) { matched = w; break; }
                    }
                  }
                  const b = getBtn();
                  if (!b || b.disabled) return {ok: false};
                  b.click();
                  return {ok: true, matched};
                })()""", await_promise=True, timeout=12.0)
                proof["steps"].append({"step": "confirm_reset_muse", "res": r_conf})
                if not (isinstance(r_conf, dict) and r_conf.get("ok")):
                    return False, {**proof, "error": "reset_confirm_failed"}

                await asyncio.sleep(25.0)
            finally:
                await self.driver._checkin(tab)

            # 5. Dispose BrowserContext & verify independently on a fresh context
            for tb in list(self.driver._tabs.get(account.id, [])):
                await self.driver._close_tab(tb)
            self.driver._tabs.pop(account.id, None)
            cid = self.driver._contexts.pop(account.id, None)
            if cid:
                await self.driver._dispose_context(cid)
            self._uploaded_assets.clear()
            await asyncio.sleep(4.0)

            tab2 = await self.driver._checkout(account)
            try:
                await self.driver._new_thread(tab2)
                await asyncio.sleep(2.0)
                sb_count = await tab2.session.evaluate("""(() => {
                  return [...document.querySelectorAll('a[href*="/thread/"]')]
                    .filter(a => { const h = a.getAttribute('href') || ''; return h && !h.endsWith('/thread/new'); }).length;
                })()""", timeout=5.0)
                proof["sidebar_threads"] = int(sb_count or 0)
                # Verify VM media_library & MEMORY.md are wiped
                base = await self.driver._state(tab2)
                base_count = base.get("agentCount", 0)
                await self.driver._send(
                    tab2,
                    "Run `test ! -d /home/hatch/workspace/user/media_library && test ! -f /home/hatch/MEMORY.md && echo VM_CLEAN_VERIFIED || echo VM_DIRTY` and paste raw stdout.",
                    wait=15.0,
                )
                last_text = ""
                stable = 0
                started = time.monotonic()
                while time.monotonic() - started < 90.0:
                    await asyncio.sleep(1.0)
                    st = await self.driver._state(tab2)
                    if st.get("agentCount", 0) <= base_count:
                        continue
                    txt = st.get("lastText", "")
                    if txt != last_text:
                        last_text = txt
                        stable = 0
                        continue
                    if not st.get("generating") and not st.get("subagentWorking"):
                        stable += 1
                        if stable >= 5:
                            break
                vm_clean = "VM_CLEAN_VERIFIED" in last_text
                proof["vm_clean"] = vm_clean
                proof["vm_check_excerpt"] = last_text[:300]
                verified = (proof["sidebar_threads"] == 0) and vm_clean
                proof["verified_at"] = int(time.time())
                return verified, proof
            finally:
                await self.driver._checkin(tab2)
        except Exception as exc:
            return False, {**proof, "error": f"{type(exc).__name__}: {exc}"}

    async def _download_stream(self, tab: Tab, url: str, dest: Path) -> None:
        res = await tab.session.evaluate(
            _stream_download_js(url, self.max_download_bytes),
            await_promise=True,
            timeout=self.download_timeout_s,
        )
        if not isinstance(res, dict) or not res.get("ok") or not res.get("b64"):
            raise EditExecutionError("PROVIDER_UNCERTAIN", f"Tải tệp đầu ra thất bại: {res}", http_status=502, uncertain=True)
        dest.write_bytes(base64.b64decode(res["b64"]))

    async def _extract_turn_outputs(
        self,
        tab: Tab,
        base_att_count: int,
        ctx: EditJobContext,
    ) -> list[VerifiedArtifact]:
        """R3: Extract only turn-scoped attachments; handle lazyVideo, multi-video wrappers & lazy audio."""
        from ..drivers.browser import dom

        all_atts: list[dict[str, Any]] = await tab.session.evaluate(EDIT_ATTACHMENTS_JS, timeout=10.0) or []
        new_atts = all_atts[base_att_count:]
        ctx.output_dir.mkdir(parents=True, exist_ok=True)
        verified: list[VerifiedArtifact] = []
        seq = 0

        for att in new_atts:
            att_idx = int(att["idx"])
            if att.get("isVideoCard"):
                wrapper_count = max(1, int(att.get("videoWrapperCount") or 0))
                for w_idx in range(wrapper_count):
                    ctx.assert_lease_valid()
                    clicked = await tab.session.evaluate(_click_video_wrapper_js(att_idx, w_idx), timeout=5.0)
                    if not clicked:
                        continue
                    vid_src = ""
                    deadline = time.monotonic() + 12.0
                    while time.monotonic() < deadline:
                        await asyncio.sleep(0.4)
                        vid = await tab.session.evaluate(dom.DIALOG_VIDEO, timeout=5.0)
                        if isinstance(vid, dict) and vid.get("src"):
                            vid_src = str(vid["src"])
                            break
                    await self.driver._close_dialog(tab)
                    if vid_src:
                        seq += 1
                        dest = ctx.output_dir / f"{ctx.job_id}_v{seq}.mp4"
                        await self._download_stream(tab, vid_src, dest)
                        verified.append(verify_media_file(dest, asset_id=f"out_{ctx.job_id}_v{seq}", expected_kind="video", max_bytes=self.max_download_bytes))
            elif att.get("isAudioCard"):
                ctx.assert_lease_valid()
                src = (att.get("audios") or [""])[0]
                if not src:
                    src = str(await tab.session.evaluate(_click_audio_card_js(att_idx), timeout=5.0) or "")
                    await asyncio.sleep(0.5)
                if src:
                    seq += 1
                    dest = ctx.output_dir / f"{ctx.job_id}_a{seq}.mp3"
                    await self._download_stream(tab, src, dest)
                    verified.append(verify_media_file(dest, asset_id=f"out_{ctx.job_id}_a{seq}", expected_kind="audio", max_bytes=self.max_download_bytes))
        return verified

    async def execute(self, ctx: EditJobContext) -> EditExecutionResult:
        from ..drivers.base import InputImage
        from ..errors import UpstreamAuthError, UpstreamQuotaError

        if ctx.muse_account is None:
            raise EditExecutionError("ACCOUNT_ERROR", "Thiếu thông tin tài khoản Muse cho MuseCloudEditExecutor.", http_status=503)

        # Pre-upload lease & operation check
        ctx.assert_lease_valid()
        ops, out_spec = validate_operations(ctx.operations, ctx.output, set(ctx.asset_paths))

        # Run local Vietnamese ASR before touching Muse Cloud if requested
        local_extra_artifacts: list[VerifiedArtifact] = []
        ctx.output_dir.mkdir(parents=True, exist_ok=True)
        for op in ops:
            if op["type"] == "subtitle" and op.get("auto_asr") and not op.get("srt_text"):
                if self.asr_worker is None:
                    raise EditExecutionError("ASR_UNAVAILABLE", "Worker ASR cục bộ chưa sẵn sàng.", http_status=503)
                from .asr import ASRError

                src_aid = str(op.get("asset_id") or next(iter(ctx.asset_paths)))
                try:
                    srt_text, _ = await self.asr_worker.transcribe_to_srt(ctx.asset_paths[src_aid])
                except ASRError as exc:
                    raise EditExecutionError(exc.code, exc.message, http_status=503) from None
                op["srt_text"] = srt_text
                srt_path = ctx.output_dir / f"{ctx.job_id}_asr_vi.srt"
                srt_path.write_text(srt_text, encoding="utf-8")
                local_extra_artifacts.append(
                    verify_media_file(srt_path, asset_id=f"out_{ctx.job_id}_srt", expected_kind="subtitle")
                )

        # Determine which assets still need uploading on this project/thread
        already_uploaded = self._uploaded_assets.get(ctx.project_id, set()) if ctx.thread_url else set()
        to_upload_ids = [aid for aid in ctx.asset_paths if aid not in already_uploaded]
        reused_ids = [aid for aid in ctx.asset_paths if aid in already_uploaded]

        attached_files_map: dict[str, str] = {}
        inputs: list[InputImage] = []
        ext_map = {"image/jpeg": "jpg", "video/quicktime": "mov", "audio/mpeg": "mp3", "audio/mp4": "m4a"}
        for idx, aid in enumerate(to_upload_ids, 1):
            p = ctx.asset_paths[aid]
            mime = detect_mime_from_bytes(p)
            ext = ext_map.get(mime, mime.split("/")[-1])
            attached_files_map[aid] = f"input_{idx}.{ext} ({mime})"
            inputs.append(InputImage(p.read_bytes(), mime))

        prompt = compile_structured_edit_prompt(
            ops,
            out_spec,
            ctx.context_payload,
            attached_files_map=attached_files_map or None,
            reused_asset_ids=reused_ids or None,
        )

        tab = await self.driver._checkout(ctx.muse_account)
        dispatched = False
        try:
            if ctx.thread_url and "/thread/" in ctx.thread_url and not ctx.thread_url.endswith("/new"):
                current_href = ""
                try:
                    current_href = (await self.driver._href(tab) or "").rstrip("/")
                except Exception:
                    current_href = ""
                target_href = ctx.thread_url.rstrip("/")
                if current_href != target_href:
                    await tab.session.send("Page.navigate", {"url": ctx.thread_url})
                    await asyncio.sleep(1.0)
                    from ..drivers.browser import dom as _dom

                    for _ in range(60):
                        await asyncio.sleep(0.5)
                        pstate = await tab.session.evaluate(_dom.PAGE_STATE, timeout=5.0) or {}
                        st_wait = await self.driver._state(tab)
                        if pstate.get("ready") and pstate.get("inputEnabled") and st_wait.get("agentCount", 0) >= 1:
                            break
                    await asyncio.sleep(1.0)
            else:
                await self.driver._new_thread(tab)

            base = await self.driver._state(tab)
            base_count = base.get("agentCount", 0)
            base_atts = len(base.get("attachments", []))

            # Upload files with upload_timeout_s
            ctx.assert_lease_valid()
            if inputs:
                if len(inputs) > 1 or any(not i.mime.startswith("image/") for i in inputs):
                    await asyncio.wait_for(self.driver._attach_checked(tab, inputs), timeout=self.upload_timeout_s)
                else:
                    await asyncio.wait_for(self.driver._attach(tab, inputs), timeout=self.upload_timeout_s)

            # Pre-submit lease & generation check
            ctx.assert_lease_valid()
            dispatched = True
            if inputs:
                await self.driver._send(tab, prompt, wait=self.upload_timeout_s, media_upload=True, expected_files=len(inputs))
            else:
                await self.driver._send(tab, prompt, wait=15.0)

            # Wait for processing with process_timeout_s (NEVER auto-approve approval cards!)
            started = time.monotonic()
            last_text = ""
            stable = 0
            asked_attach = False
            while time.monotonic() - started < self.process_timeout_s:
                await asyncio.sleep(1.0)
                st = await self.driver._state(tab)
                if st.get("approval"):
                    await self.driver._deny_approvals(tab)
                    raise EditExecutionError(
                        "OPERATION_FORBIDDEN",
                        "Muse AI yêu cầu duyệt dịch vụ ngoài (approval card) — đã từ chối theo chính sách.",
                        http_status=403,
                    )
                if st.get("agentCount", 0) <= base_count:
                    continue
                text = st.get("lastText", "")
                if _AI_GEN_DOM_RE.search(text):
                    raise EditExecutionError(
                        "OPERATION_FORBIDDEN",
                        "Phát hiện dấu hiệu gọi tool tạo sinh AI trong phiên Edit — từ chối đầu ra.",
                        http_status=403,
                    )
                if text != last_text:
                    last_text = text
                    stable = 0
                    continue
                if not st.get("generating") and not st.get("subagentWorking"):
                    stable += 1
                    if stable >= 6:
                        new_atts_now = (st.get("attachments") or [])[base_atts:]
                        if not new_atts_now and not asked_attach:
                            asked_attach = True
                            base_count = st.get("agentCount", 0)
                            await self.driver._send(
                                tab,
                                "Please attach the final output MP4 file directly here in the chat so I can download it.",
                                wait=15.0,
                            )
                            stable = 0
                            last_text = ""
                            continue
                        break
                else:
                    stable = 0
            else:
                raise EditExecutionError(
                    "PROVIDER_UNCERTAIN",
                    "Quá thời gian chờ Muse Cloud xử lý — giữ trạng thái đối soát, không tự gửi lại.",
                    http_status=504,
                    uncertain=True,
                )

            # Pre-download lease & generation check
            ctx.assert_lease_valid()
            outputs = await self._extract_turn_outputs(tab, base_atts, ctx)
            if not outputs:
                raise EditExecutionError(
                    "PROVIDER_UNCERTAIN",
                    "Muse Cloud hoàn tất nhưng chưa tìm thấy tệp thành phẩm hợp lệ để tải.",
                    http_status=502,
                    uncertain=True,
                )
            href = await self.driver._href(tab)
            final_thread_url = href if "/thread/" in href and not href.endswith("/new") else ctx.thread_url
            if final_thread_url:
                self._uploaded_assets.setdefault(ctx.project_id, set()).update(to_upload_ids)
            return EditExecutionResult(
                outputs=outputs + local_extra_artifacts,
                thread_url=final_thread_url,
                provider_mode="muse_cloud",
                cancel_confirmed=False,
                diagnostics={
                    "uploaded_this_turn": to_upload_ids,
                    "reused_from_workspace": reused_ids,
                    "reply_preview": last_text[:300],
                },
            )
        except EditExecutionError:
            raise
        except UpstreamAuthError as exc:
            raise EditExecutionError("AUTH_REQUIRED", f"Phiên đăng nhập Muse AI hết hạn: {exc}", http_status=503) from None
        except UpstreamQuotaError as exc:
            raise EditExecutionError("QUOTA_EXHAUSTED", f"Tài khoản Muse AI hết hạn mức: {exc}", http_status=429) from None
        except Exception as exc:
            if dispatched:
                raise EditExecutionError(
                    "PROVIDER_UNCERTAIN",
                    f"Mất kết nối/ACK sau khi gửi lên Muse Cloud ({type(exc).__name__}). Không tự gửi lại.",
                    http_status=504,
                    uncertain=True,
                ) from None
            raise EditExecutionError("ACCOUNT_ERROR", f"Lỗi chuẩn bị phiên Muse Cloud: {type(exc).__name__}", http_status=503) from None
        finally:
            await self.driver._checkin(tab)


__all__ = [
    "ALLOWED_ASPECT_RATIOS",
    "ALLOWED_OPERATIONS",
    "EDIT_STREAM_MAX_BYTES",
    "EXPORT_HEIGHTS",
    "PREVIEW_HEIGHTS",
    "EditExecutionError",
    "EditExecutionResult",
    "EditExecutor",
    "EditJobContext",
    "MockEditExecutor",
    "MuseCloudEditExecutor",
    "VerifiedArtifact",
    "compile_structured_edit_prompt",
    "validate_operations",
    "verify_media_file",
]

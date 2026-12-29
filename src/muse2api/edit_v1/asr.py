"""R4: Local Vietnamese ASR Worker (faster-whisper, offline-only, concurrency=1).

Hard rules (ME-1.0 / R4):
- Never calls external ASR services (no Microsoft, no cloud APIs).
- Never auto-downloads large models (always ``local_files_only=True``).
- Enforces concurrency=1 per host with explicit backpressure (``ASR_UNAVAILABLE``).
- Always cleans up temporary extracted WAV files in ``finally``.
- If disabled or missing local model/package, fails gracefully with ``ASR_UNAVAILABLE``
  without affecting basic video editing capabilities.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.media_refs import _tool


class ASRError(RuntimeError):
    """Structured ASR error carrying ME-1.0 stable error code."""

    def __init__(self, message: str, *, code: str = "ASR_UNAVAILABLE") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ASRSegment:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class ASRCapability:
    enabled: bool
    engine: str
    model: str
    device: str
    max_concurrency: int
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "engine": self.engine,
            "model": self.model,
            "device": self.device,
            "max_concurrency": self.max_concurrency,
            "reason": self.reason,
        }


def _hf_cache_dir() -> Path:
    custom = os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE")
    if custom:
        return Path(custom)
    return Path.home() / ".cache" / "huggingface" / "hub"


def _has_cached_faster_whisper_model(model_name: str) -> bool:
    """Check whether a Systran faster-whisper model is already cached locally (zero network)."""
    cache = _hf_cache_dir()
    if not cache.is_dir():
        return False
    # Support both short name ("small") and full repo name ("Systran/faster-whisper-small")
    short = model_name.split("/")[-1]
    if not short.startswith("faster-whisper-"):
        short = f"faster-whisper-{short}"
    repo_dir = cache / f"models--Systran--{short}"
    if not repo_dir.is_dir():
        return False
    snapshots = repo_dir / "snapshots"
    return snapshots.is_dir() and any(snapshots.iterdir())


def _cuda_runtime_available() -> bool:
    if importlib.util.find_spec("ctranslate2") is None:
        return False
    try:
        import ctranslate2  # type: ignore[import-untyped]

        if ctranslate2.get_cuda_device_count() <= 0:
            return False
        if os.name == "nt":
            import ctypes

            ctypes.WinDLL("cublas64_12.dll")
        return True
    except Exception:
        return False


def _detect_device() -> str:
    if os.environ.get("MUSE2API_EDIT_ASR_DEVICE"):
        return os.environ["MUSE2API_EDIT_ASR_DEVICE"].strip().lower()
    return "cuda" if _cuda_runtime_available() else "cpu"


def probe_asr_capability(
    *,
    model: str = "small",
    enabled_override: bool | None = None,
) -> ASRCapability:
    """Truthfully report local Vietnamese ASR readiness without downloading anything."""
    env_flag = os.environ.get("MUSE2API_EDIT_ASR_ENABLED")
    if enabled_override is False or (enabled_override is None and env_flag in ("0", "false", "False")):
        return ASRCapability(
            enabled=False,
            engine="faster-whisper",
            model=model,
            device="none",
            max_concurrency=1,
            reason="disabled_by_config",
        )
    if importlib.util.find_spec("faster_whisper") is None:
        return ASRCapability(
            enabled=False,
            engine="faster-whisper",
            model=model,
            device="none",
            max_concurrency=1,
            reason="faster_whisper_not_installed",
        )
    if not _has_cached_faster_whisper_model(model):
        return ASRCapability(
            enabled=False,
            engine="faster-whisper",
            model=model,
            device="none",
            max_concurrency=1,
            reason=f"local_model_not_cached:{model}",
        )
    return ASRCapability(
        enabled=True,
        engine="faster-whisper",
        model=model,
        device=_detect_device(),
        max_concurrency=1,
        reason=None,
    )


def _format_srt_ts(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _wrap_subtitle_lines(text: str, *, max_chars_per_line: int = 42, max_lines: int = 2) -> list[str]:
    """Wrap Vietnamese subtitle text cleanly onto at most ``max_lines`` lines."""
    clean = " ".join(unicodedata.normalize("NFC", text).split())
    if not clean:
        return []
    if len(clean) <= max_chars_per_line:
        return [clean]
    words = clean.split(" ")
    if max_lines == 2:
        # Balanced 2-line split near midpoint when total fits comfortably.
        best_idx = 1
        best_score = 10**9
        for i in range(1, len(words)):
            left = " ".join(words[:i])
            right = " ".join(words[i:])
            overflow = max(0, len(left) - max_chars_per_line) + max(0, len(right) - max_chars_per_line)
            score = overflow * 100 + abs(len(left) - len(right))
            if score < best_score:
                best_score = score
                best_idx = i
        left = " ".join(words[:best_idx])
        right = " ".join(words[best_idx:])
        return [left, right]
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if len(cand) <= max_chars_per_line or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def normalize_vietnamese_srt(
    segments: list[ASRSegment],
    *,
    max_chars_per_line: int = 42,
    max_lines: int = 2,
    min_duration_ms: int = 300,
) -> str:
    """Normalize ASR segments into strict UTF-8 NFC SRT:
    - Preserves Vietnamese diacritics (NFC).
    - Guarantees strictly monotonic non-overlapping millisecond timestamps.
    - Wraps long sentences to at most ``max_lines`` lines (default 2 per Skill).
    - Splits overly long text cues into sequential sub-cues so nothing is truncated.
    """
    normalized: list[ASRSegment] = []
    max_cue_chars = max_chars_per_line * max_lines
    prev_end = 0
    for seg in segments:
        text = " ".join(unicodedata.normalize("NFC", seg.text).split())
        if not text:
            continue
        start = max(prev_end, int(seg.start_ms))
        end = max(start + min_duration_ms, int(seg.end_ms))
        if len(text) <= max_cue_chars:
            normalized.append(ASRSegment(start, end, text))
            prev_end = end
            continue
        # Split long utterance proportionally across multiple 2-line cues
        words = text.split(" ")
        chunks: list[str] = []
        buf = ""
        for w in words:
            cand = f"{buf} {w}".strip()
            if len(cand) <= max_cue_chars or not buf:
                buf = cand
            else:
                chunks.append(buf)
                buf = w
        if buf:
            chunks.append(buf)
        total_dur = max(end - start, len(chunks) * min_duration_ms)
        total_len = sum(len(c) for c in chunks) or 1
        cursor = start
        for idx, chunk in enumerate(chunks):
            if idx == len(chunks) - 1:
                c_end = max(cursor + min_duration_ms, start + total_dur)
            else:
                share = max(min_duration_ms, round(total_dur * (len(chunk) / total_len)))
                c_end = cursor + share
            normalized.append(ASRSegment(cursor, c_end, chunk))
            cursor = c_end
        prev_end = cursor

    blocks: list[str] = []
    for idx, seg in enumerate(normalized, 1):
        lines = _wrap_subtitle_lines(seg.text, max_chars_per_line=max_chars_per_line, max_lines=max_lines)
        if not lines:
            continue
        blocks.append(f"{idx}\n{_format_srt_ts(seg.start_ms)} --> {_format_srt_ts(seg.end_ms)}\n" + "\n".join(lines))
    return ("\n\n".join(blocks) + "\n") if blocks else ""


_SRT_BLOCK_RE = re.compile(
    r"(\d+)\s*\r?\n(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*\r?\n([\s\S]*?)(?=\r?\n\r?\n|\Z)"
)


def parse_srt(srt_text: str) -> list[ASRSegment]:
    """Parse an SRT string into ``ASRSegment`` entries (ms timestamps)."""
    out: list[ASRSegment] = []
    for m in _SRT_BLOCK_RE.finditer(srt_text.lstrip("\ufeff")):
        sh, sm, ss, sms = int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))
        eh, em, es, ems = int(m.group(6)), int(m.group(7)), int(m.group(8)), int(m.group(9))
        start_ms = ((sh * 60 + sm) * 60 + ss) * 1000 + sms
        end_ms = ((eh * 60 + em) * 60 + es) * 1000 + ems
        text = " ".join(m.group(10).split())
        if text:
            out.append(ASRSegment(start_ms, end_ms, text))
    return out


class LocalVietnameseASRWorker:
    """Concurrency=1 local Vietnamese ASR worker with backpressure, timeout & cleanup."""

    def __init__(
        self,
        *,
        model: str = "small",
        timeout_s: float = 180.0,
        acquire_timeout_s: float = 0.05,
        enabled_override: bool | None = None,
    ) -> None:
        self.model_name = model
        self.timeout_s = timeout_s
        self.acquire_timeout_s = acquire_timeout_s
        self.enabled_override = enabled_override
        self._sem = asyncio.Semaphore(1)
        self._model_instance: Any = None

    def capability(self) -> ASRCapability:
        return probe_asr_capability(model=self.model_name, enabled_override=self.enabled_override)

    def _extract_wav_16k(self, media_path: Path, wav_path: Path) -> None:
        ffmpeg = _tool("ffmpeg")
        completed = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y",
                "-i", str(media_path),
                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                str(wav_path),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0 or not wav_path.is_file() or wav_path.stat().st_size == 0:
            raise ASRError("Không tách được âm thanh 16kHz WAV từ tệp nguồn.", code="ASR_UNAVAILABLE")

    def _load_model(self, device: str) -> Any:
        if self._model_instance is not None:
            return self._model_instance
        from faster_whisper import WhisperModel  # type: ignore[import-untyped]

        compute_type = "float16" if device == "cuda" else "int8"
        try:
            self._model_instance = WhisperModel(
                self.model_name,
                device=device,
                compute_type=compute_type,
                local_files_only=True,
            )
        except Exception:
            if device == "cuda":
                self._model_instance = WhisperModel(
                    self.model_name,
                    device="cpu",
                    compute_type="int8",
                    local_files_only=True,
                )
            else:
                raise
        return self._model_instance

    def _run_model(self, wav_path: Path, device: str) -> list[ASRSegment]:
        model = self._load_model(device)
        raw_segments, _info = model.transcribe(
            str(wav_path),
            language="vi",
            vad_filter=True,
            beam_size=5,
        )
        out: list[ASRSegment] = []
        for seg in raw_segments:
            text = (seg.text or "").strip()
            if text:
                out.append(ASRSegment(int(round(seg.start * 1000)), int(round(seg.end * 1000)), text))
        return out

    def _transcribe_sync(self, media_path: Path, device: str) -> list[ASRSegment]:
        with tempfile.TemporaryDirectory(prefix="muse-edit-asr-") as tmp:
            wav_path = Path(tmp) / "audio_16k.wav"
            self._extract_wav_16k(media_path, wav_path)
            try:
                return self._run_model(wav_path, device)
            except Exception:
                if device == "cuda":
                    self._model_instance = None
                    return self._run_model(wav_path, "cpu")
                raise

    async def transcribe_to_srt(
        self,
        media_path: Path,
        *,
        max_chars_per_line: int = 42,
        max_lines: int = 2,
    ) -> tuple[str, list[ASRSegment]]:
        cap = self.capability()
        if not cap.enabled:
            raise ASRError(f"ASR tiếng Việt cục bộ chưa sẵn sàng ({cap.reason}).", code="ASR_UNAVAILABLE")
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=self.acquire_timeout_s)
        except TimeoutError:
            raise ASRError("Worker ASR cục bộ đang bận (concurrency=1). Thử lại sau.", code="ASR_UNAVAILABLE") from None
        try:
            segments = await asyncio.wait_for(
                asyncio.to_thread(self._transcribe_sync, media_path, cap.device),
                timeout=self.timeout_s,
            )
            srt = normalize_vietnamese_srt(
                segments,
                max_chars_per_line=max_chars_per_line,
                max_lines=max_lines,
            )
            return srt, segments
        except TimeoutError:
            raise ASRError("Quá thời gian nhận dạng giọng nói cục bộ.", code="ASR_UNAVAILABLE") from None
        except ASRError:
            raise
        except Exception as exc:
            raise ASRError(f"Lỗi worker ASR cục bộ: {type(exc).__name__}", code="ASR_UNAVAILABLE") from None
        finally:
            self._sem.release()

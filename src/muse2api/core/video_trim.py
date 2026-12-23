"""Cut a generated video to its first seconds."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from ..errors import InvalidRequest
from .media_refs import _run

log = logging.getLogger(__name__)


def trim_ready() -> bool:
    """Whether ffmpeg is there, asked before quota is spent on a video that needs it."""
    try:
        _run("ffmpeg", ["-version"])
    except InvalidRequest:
        return False
    return True


def trim_video(data: bytes, seconds: int) -> bytes:
    """The first ``seconds`` as MP4. A video that cannot be cut is returned whole, not lost."""
    with tempfile.TemporaryDirectory(prefix="muse2api-trim-") as tmp:
        source, target = Path(tmp) / "in.mp4", Path(tmp) / "out.mp4"
        source.write_bytes(data)
        try:
            # Encoded again: a stream copy cannot end exactly between two key frames.
            _run("ffmpeg", ["-nostdin", "-y", "-i", str(source), "-t", str(seconds),
                            "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast",
                            "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                            "-movflags", "+faststart", str(target)])
            return target.read_bytes()
        except (InvalidRequest, OSError):
            log.warning("could not cut the video to %d s; returning it whole", seconds)
            return data

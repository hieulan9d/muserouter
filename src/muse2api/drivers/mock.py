"""Offline driver used for development, tests and front-end work.

It needs no accounts and returns deterministic output, so the whole API surface
can be exercised without touching muse.ai.
"""

from __future__ import annotations

import asyncio
import struct
import tempfile
import time
import zlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from ..accounts.model import Account
from ..core.models import IMAGE_V2, VIDEO_V2
from .base import (
    ChatRequest,
    DriverCapabilities,
    ImageRequest,
    MediaResult,
    MuseDriver,
    SessionInfo,
    VideoRequest,
)


def _solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _mock_dispatch(req: ImageRequest | VideoRequest) -> None:
    # Deliberately labelled simulation. Never manufacture evidence for a browser account.
    from ..services.tasks import note_media_phase

    receipts = [{"id": f"mock_{i}", "kind": ref.kind, "role": ref.role, "order": i, "sha256": ref.sha256}
                for i, ref in enumerate(req.references)]
    note_media_phase(referenceReceipts=receipts, actualModel=req.model,
                     phase="dispatching", dispatchAt=time.time_ns() // 1_000_000,
                     **({"requestedSeconds": req.duration, "durationSource": req.duration_source}
                        if isinstance(req, VideoRequest) else {}))


def _dimensions(size: str | None) -> tuple[int, int]:
    x, y = map(int, (size or "1:1").split(":"))
    scale = max(4, 64 // max(x, y)) * 2
    return x * scale, y * scale


def _mock_video(size: str | None, duration: int) -> bytes:
    """Exercise the real output inspector with a small, playable synthetic fixture."""
    from ..core.media_refs import _run

    width, height = _dimensions(size)
    with tempfile.TemporaryDirectory(prefix="muse-mock-") as folder:
        path = Path(folder) / "fixture.mp4"
        _run("ffmpeg", [
            "-nostdin", "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=12",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000", "-t", str(duration),
            "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ])
        return path.read_bytes()


class MockDriver(MuseDriver):
    name = "mock"
    requires_account = False
    capabilities = DriverCapabilities(
        chat=True, chat_images=True, image=True, image_edit=True, video=True, renew_session=True,
        quota=True, image_v2=True, video_v2=True,
    )

    def __init__(self, delay: float = 0.01) -> None:
        self.delay = delay

    async def chat_stream(self, account: Account, req: ChatRequest) -> AsyncIterator[str]:  # noqa: ARG002
        reply = f"[mock:{req.model}] You said: {req.prompt[-200:]}"
        videos = sum(i.mime.startswith("video/") for i in req.images)
        if len(req.images) > videos:
            reply += f" (with {len(req.images) - videos} image(s))"
        if videos:
            reply += f" (with {videos} video(s))"
        for i in range(0, len(reply), 8):
            if req.cancel and req.cancel.is_set():
                return
            await asyncio.sleep(self.delay)
            yield reply[i : i + 8]

    async def generate_image(self, account: Account, req: ImageRequest) -> list[MediaResult]:  # noqa: ARG002
        v2 = req.model == IMAGE_V2
        if v2:
            _mock_dispatch(req)
        width, height = _dimensions(req.size) if v2 else (64, 64)
        results: list[MediaResult] = []
        for i in range(max(1, req.n)):
            if req.on_progress:
                req.on_progress(int((i + 1) / max(1, req.n) * 100))
            await asyncio.sleep(self.delay)
            color = (40 + 50 * i % 200, 120, 200)
            results.append(
                MediaResult(
                    data=_solid_png(width, height, color),
                    mime="image/png",
                    kind="image",
                    width=width,
                    height=height,
                    actual_model=req.model if v2 else None,
                    revised_prompt=req.prompt,
                ),
            )
        return results

    async def generate_video(self, account: Account, req: VideoRequest) -> MediaResult:  # noqa: ARG002
        if req.model == VIDEO_V2:
            _mock_dispatch(req)
            # A deterministic choice for the synthetic bytes only, not a
            # Router request default and never an upstream duration hint.
            seconds = 7 if req.duration is None else req.duration
            data = await asyncio.to_thread(_mock_video, req.size, seconds)
            return MediaResult(data=data, mime="video/mp4", kind="video", actual_model=req.model)
        for p in (10, 40, 70, 100):
            await asyncio.sleep(self.delay)
            if req.on_progress:
                req.on_progress(p)
        # Not a playable video; placeholder bytes with the right mime for plumbing tests.
        return MediaResult(data=b"\x00\x00\x00\x18ftypmp42mock", mime="video/mp4", kind="video")

    async def renew_session(self, account: Account) -> SessionInfo:  # noqa: ARG002
        return SessionInfo(ok=True, meta={"driver": "mock"})

    async def quota(self, account: Account) -> dict[str, Any]:  # noqa: ARG002
        """Deterministic fake quota snapshot for plumbing tests and front-end work."""
        return {
            "plan": "free",
            "messages_used": 0,
            "messages_limit": 100,
            "messages_remaining": 100,
            "media_used": 0,
            "media_limit": 20,
            "media_remaining": 20,
            "resets_at": None,
        }

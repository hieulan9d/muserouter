"""Tests for lazy-loaded video attachment cards on muse.ai."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest

from muse2api.config import Settings
from muse2api.drivers.browser import dom
from muse2api.drivers.browser.driver import BrowserDriver, _Tab
from muse2api.errors import UpstreamError


class _LazyVideoSession:
    closed = False

    def __init__(self, *, video_bytes: bytes = b"\x00\x00\x00\x18ftypmp42fake-mp4-data", fail_download: bool = False) -> None:
        self.calls: list[str] = []
        self.dialog_open = False
        self.dialog_closed = False
        self.video_bytes = video_bytes
        self.fail_download = fail_download

    async def evaluate(self, expression: str, *, await_promise: bool = False, timeout: float = 30.0) -> Any:
        _ = await_promise, timeout
        self.calls.append(expression)
        if expression == dom.open_video_card(0):
            self.dialog_open = True
            return True
        if expression == dom.DIALOG_VIDEO:
            assert self.dialog_open
            return {"src": "blob:https://muse.ai/video-123", "w": 720, "h": 1280, "ready": 4}
        if expression == dom.CLOSE_DIALOG:
            self.dialog_open = False
            self.dialog_closed = True
            return True
        if "blob:https://muse.ai/video-123" in expression:
            assert self.dialog_open
            if self.fail_download:
                return {"ok": False, "err": "fetch failed"}
            return {"ok": True, "mime": "video/mp4", "b64": base64.b64encode(self.video_bytes).decode()}
        raise AssertionError(f"unexpected evaluate: {expression[:120]}")

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        _ = method, params
        return {}


async def test_step_media_opens_lazy_video_and_download_closes_dialog(tmp_path: Path) -> None:
    drv = BrowserDriver(Settings(_env_file=None, data_dir=tmp_path))  # type: ignore[call-arg]
    session = _LazyVideoSession()
    tab = _Tab("a0", "ctx", "t0", session)  # type: ignore[arg-type]
    ctx: dict[str, Any] = {
        "base_atts": 0,
        "base_count": 0,
        "grace": 90.0,
        "denied": False,
        "asked": False,
        "text_done_at": None,
        "busy": False,
        "lazy_tried_at": {},
    }
    st = {
        "agentCount": 1,
        "lastText": "Your video is ready.",
        "generating": False,
        "approval": False,
        "attachments": [
            {
                "tid": "hatch-chat-attachment-presentation-video",
                "kind": "image",
                "src": "blob:https://muse.ai/poster-123",
                "w": 498,
                "h": 885,
                "lazyVideo": True,
            }
        ],
    }

    outcome, payload = await drv._step_media(tab, st, "video", ctx)
    assert outcome == "fresh"
    assert payload is not None
    assert payload["src"] == "blob:https://muse.ai/video-123"
    assert payload["w"] == 720 and payload["h"] == 1280
    assert payload.get("_from_dialog") is True

    result = await drv._download(tab, payload, "video")
    assert result.data == session.video_bytes
    assert result.mime == "video/mp4"
    assert result.width == 720 and result.height == 1280
    assert session.dialog_closed is True


async def test_reject_webp_preview_even_when_labelled_video(tmp_path: Path) -> None:
    drv = BrowserDriver(Settings(_env_file=None, data_dir=tmp_path))  # type: ignore[call-arg]
    session = _LazyVideoSession(video_bytes=b"RIFF0000WEBPVP8 ")
    session.dialog_open = True
    tab = _Tab("a0", "ctx", "t0", session)  # type: ignore[arg-type]
    with pytest.raises(UpstreamError, match="preview"):
        await drv._download(tab, {"src": "blob:https://muse.ai/video-123"}, "video")


async def test_download_still_closes_dialog_on_fetch_error(tmp_path: Path) -> None:
    drv = BrowserDriver(Settings(_env_file=None, data_dir=tmp_path))  # type: ignore[call-arg]
    session = _LazyVideoSession(fail_download=True)
    session.dialog_open = True
    tab = _Tab("a0", "ctx", "t0", session)  # type: ignore[arg-type]
    att = {"kind": "video", "src": "blob:https://muse.ai/video-123", "_from_dialog": True}

    with pytest.raises(UpstreamError, match="failed to download generated video"):
        await drv._download(tab, att, "video")
    assert session.dialog_closed is True


async def test_manual_profile_and_pending_attachment_timeout_guard(tmp_path: Path, monkeypatch) -> None:
    from muse2api.drivers.browser import driver as drv_mod

    drv = BrowserDriver(Settings(_env_file=None, data_dir=tmp_path))  # type: ignore[call-arg]

    class _ModalSession:
        closed = False

        async def evaluate(self, expression: str, *, await_promise: bool = False, timeout: float = 30.0) -> Any:
            _ = await_promise, timeout
            if expression == dom.CHAT_STATE:
                return {"profileRequired": True}
            if expression == dom.DIAGNOSE_ATTACHMENTS:
                return '<div data-testid="hatch-chat-attachment-presentation-video"></div>'
            return None

    tab = _Tab("a0", "ctx", "t0", _ModalSession())  # type: ignore[arg-type]
    with pytest.raises(UpstreamError) as caught:
        await drv._wait_media(tab, {}, "video", 2, on_progress=None, cancel=None)
    assert caught.value.code == "media_submission_unknown" and not caught.value.retryable
    assert tab.stale
    assert ".click(" not in dom.PROFILE_REQUIRED and "dispatchEvent" not in dom.PROFILE_REQUIRED

    now = [1000.0]
    monkeypatch.setattr(drv_mod.time, "monotonic", lambda: now[0])
    ctx: dict[str, Any] = {
        "base_atts": 0,
        "base_count": 0,
        "grace": 90.0,
        "denied": False,
        "asked": False,
        "text_done_at": None,
        "busy": False,
        "lazy_tried_at": {},
        "pending_since": None,
    }
    pending_st = {
        "agentCount": 1,
        "lastText": "Video ready.",
        "generating": False,
        "approval": False,
        "attachments": [{"tid": "hatch-chat-attachment-presentation-video", "kind": "unknown", "src": ""}],
    }
    outcome, _ = await drv._step_media(tab, pending_st, "video", ctx)
    assert outcome == "continue" and ctx["pending_since"] == 1000.0

    now[0] = 1121.0
    with pytest.raises(UpstreamError, match="did not expose a downloadable media stream"):
        await drv._step_media(tab, pending_st, "video", ctx)


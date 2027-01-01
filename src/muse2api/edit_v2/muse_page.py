"""One skill_agent turn on the muse.ai page: thread, files, prompt, answer, video.

The rules that keep a turn honest:
- a turn runs in the thread of its own project, never in the one the tab shows by chance;
- nothing is sent until every file is visible in the composer and the send button works;
- only a video that is new in this turn counts. The customer's own footage and the
  results of earlier turns are recognised by hash, wherever the page lists them.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..drivers.browser import dom
from ..drivers.browser.cdp import CDPError
from ..drivers.browser.driver import BrowserDriver
from .browser_pool import (
    DOM_CLICK_DENY_AND_STOP_JS,
    DOM_IGNORE_OLD_SPINNERS_JS,
    ContextLeaseSlot,
    EditSandboxBrowserPool,
)
from .models import EditV2Error

log = logging.getLogger(__name__)
NEW_THREAD = "https://muse.ai/thread/new"
_THREAD_PATH = re.compile(r"^/thread/(?!new/?$)[A-Za-z0-9_-]{1,128}/?$")
MAX_RESULT_BYTES = 100 * 1024 * 1024
PAGE_READY_S = 90.0
RELOAD_AFTER_S = 45.0
NAVIGATE_S = 30.0
SIGNED_OUT_S = 10.0  # the start page shows a sign-in button for a moment while it loads
ATTACH_S = 120.0
SEND_S = 60.0
SETTLE_S = 25.0
SPINNER_S = 8.0
_TRANSIENT = (CDPError, ConnectionError, TimeoutError)

ASK_ATTACH = ("Please attach the final .mp4 file here in the chat as a single attachment. "
              "Do not upload it anywhere else.")


@dataclass
class TurnFile:
    """A file for this turn: the name Muse sees, and what it is for."""
    key: str
    path: Path
    name: str
    role: str
    sha256: str = ""


@dataclass
class Video:
    data: bytes
    sha256: str


@dataclass
class _Base:
    agents: int = 0
    attachments: int = 0
    known: set[str] = field(default_factory=set)


def thread_path(url: str | None) -> str | None:
    """The path of a real muse.ai conversation, or None."""
    parts = urlsplit(url or "")
    if parts.scheme != "https" or parts.hostname not in ("muse.ai", "www.muse.ai"):
        return None
    return parts.path.rstrip("/") if _THREAD_PATH.match(parts.path) else None


class MusePage:
    def __init__(self, pool: EditSandboxBrowserPool, slot: ContextLeaseSlot, *,
                 assert_active: Callable[[], None], deadline: float) -> None:
        self.pool, self.slot, self.session = pool, slot, slot.session
        self.assert_active, self.deadline = assert_active, deadline
        self.seen: dict[str, Any] = {}  # the last page state, to say why a page was not ready

    # ------------------------------------------------------------ thread
    async def _page(self) -> dict[str, Any]:
        with contextlib.suppress(*_TRANSIENT):
            return await self.session.evaluate(dom.PAGE_STATE, timeout=5.0) or {}
        return {}

    async def _wait_ready(self, path: str, limit: float) -> bool:
        end, signed_out = time.monotonic() + limit, None
        while time.monotonic() < end:
            self.assert_active()
            state = await self._page()
            self.seen = state or self.seen
            if state.get("profileRequired"):
                raise EditV2Error(502, "MUSE_LOGIN_REQUIRED", "The Muse account must finish its profile first.")
            if state.get("loginRequired") and not state.get("connecting"):
                signed_out = signed_out or time.monotonic()
                if time.monotonic() - signed_out >= SIGNED_OUT_S:
                    raise EditV2Error(502, "MUSE_LOGIN_REQUIRED", "The Muse account is signed out.")
            elif state:
                signed_out = None
            if state.get("ready") and str(state.get("path") or "").rstrip("/") == path:
                return True
            await asyncio.sleep(0.25)
        return False

    async def _navigate(self, url: str) -> str:
        """Open a URL; "" or why it did not open. A slow page may still arrive later."""
        try:
            reply = await self.session.send("Page.navigate", {"url": url}, timeout=NAVIGATE_S)
        except TimeoutError:
            return f"muse.ai did not answer in {NAVIGATE_S:.0f} s"
        return str(reply.get("errorText") or "")

    async def open_thread(self, project_id: str, saved_url: str | None) -> bool:
        """Show the project's thread. True when it is a new one, without history."""
        slot = self.slot
        saved = thread_path(slot.thread_url if slot.project_id == project_id else None) or thread_path(saved_url)
        if saved and slot.project_id == project_id and await self._wait_ready(saved, 1.0):
            return False
        slot.project_id, slot.thread_url = project_id, None
        slot.attached_assets.clear()  # this tab has shown Muse nothing for this thread yet
        if saved:
            await self._navigate("https://muse.ai" + saved)
            if await self._wait_ready(saved, PAGE_READY_S) and await self._history_loaded():
                slot.thread_url = "https://muse.ai" + saved
                return False
        return await self.new_thread()

    async def new_thread(self) -> bool:
        """Show an empty thread. Always True: it has no history."""
        self.slot.thread_url = None
        self.slot.attached_assets.clear()
        self.seen = {}
        if (why := await self._navigate(NEW_THREAD)).startswith("net::"):
            await asyncio.sleep(2)
            why = await self._navigate(NEW_THREAD)
        ready = not why.startswith("net::") and await self._wait_ready("/thread/new", min(RELOAD_AFTER_S, PAGE_READY_S))
        if not ready and not why.startswith("net::"):  # a page that hangs on connecting often works after a reload
            why = await self._navigate(NEW_THREAD)
            ready = await self._wait_ready("/thread/new", PAGE_READY_S)
        if not ready:
            where = ", ".join(f"{k}={v}" for k, v in self.seen.items()) or "no page state"
            raise EditV2Error(504, "MUSE_PAGE_TIMEOUT", f"The Muse page did not become ready ({why or where}).", retryable=True)
        return True

    async def _history_loaded(self) -> bool:
        """Old messages arrive after the page is ready; wait until their number stands still."""
        last, still, end = None, 0, time.monotonic() + 20
        while time.monotonic() < end:
            state = await self.scan()
            seen = (state.get("agentCount", 0), len(state.get("attachments") or []))
            still = still + 1 if seen == last and seen[0] else 0
            if still >= 6:
                return True
            last = seen
            await asyncio.sleep(0.4)
        return False

    async def scan(self) -> dict[str, Any]:
        return await self.pool.scan(self.session)

    async def settle(self) -> str:
        """An interrupted earlier turn may still be running in this thread. Stop it.

        Returns "" when the thread can take a request, else what still looks busy. Only
        the Stop button proves work; a spinner alone is ignored after a while."""
        started, stopped, state = time.monotonic(), 0.0, {}
        while time.monotonic() - started < SETTLE_S:
            self.assert_active()
            with contextlib.suppress(*_TRANSIENT):
                state = await self.scan()
                if not state.get("generating") and not state.get("subagentWorking"):
                    return ""
                if not state.get("generating") and time.monotonic() - started >= SPINNER_S:
                    log.info("muse page: ignoring old spinners %s", state.get("busyMarks"))
                    await self.session.evaluate(DOM_IGNORE_OLD_SPINNERS_JS, timeout=5.0)
                    return ""
            if time.monotonic() - stopped >= 5:
                stopped = time.monotonic()
                await self.stop()
            await asyncio.sleep(0.5)
        return "; ".join(state.get("busyMarks") or []) or "the page did not answer"

    async def stop(self) -> None:
        with contextlib.suppress(Exception):
            await self.session.evaluate(DOM_CLICK_DENY_AND_STOP_JS, timeout=5.0)

    # ------------------------------------------------------------ input
    async def attach(self, files: list[TurnFile], work_dir: Path) -> None:
        """Add the files one by one and see each of them in the composer."""
        if not files:
            return
        folder = work_dir / "attach"
        folder.mkdir(parents=True, exist_ok=True)
        await self._composer(0, 5.0)
        for count, item in enumerate(files, 1):
            self.assert_active()
            named = folder / item.name  # Muse sees the name of the file on disk
            if not named.exists():
                try:
                    os.link(item.path, named)
                except OSError:
                    await asyncio.to_thread(shutil.copyfile, item.path, named)
            await self.pool.attach_files_cdp(self.session, [named])
            await self._composer(count, ATTACH_S)

    async def _composer(self, count: int, limit: float) -> None:
        end = time.monotonic() + limit
        while True:
            state: dict[str, Any] | None = None
            with contextlib.suppress(*_TRANSIENT):
                state = await self.session.evaluate(dom.COMPOSER_FILES, timeout=5.0)
            if state and state.get("error"):
                raise EditV2Error(502, "MUSE_ATTACH_FAILED", f"Muse refused attachment {count}.")
            if state and state.get("count") == count and not state.get("busy"):
                return
            if time.monotonic() >= end:
                raise EditV2Error(502, "MUSE_ATTACH_FAILED", f"Muse did not show attachment {count}. Nothing was sent.")
            await asyncio.sleep(0.3)

    async def send(self, prompt: str, files: int) -> None:
        filled = await self.session.evaluate(dom.fill_input(prompt), timeout=10.0) or {}
        if not filled.get("ok") or filled.get("matches") is not True:
            raise EditV2Error(502, "MUSE_SEND_FAILED", "The Muse input did not take the request. Nothing was sent.")
        script = dom.guarded_send(files) if files else dom.CLICK_SEND
        end, state = time.monotonic() + SEND_S, None
        while time.monotonic() < end:
            state = await self.session.evaluate(script, timeout=10.0)
            if state == "clicked":
                return
            if state in ("wrong-origin", "profile-required", "missing-files"):
                break
            await asyncio.sleep(0.2)
        raise EditV2Error(502, "MUSE_SEND_FAILED", f"The Muse send button was not usable ({state}). Nothing was sent.")

    # ------------------------------------------------------------ answer
    async def baseline(self, known: set[str]) -> _Base:
        state = await self.scan()
        return _Base(int(state.get("agentCount") or 0), len(state.get("attachments") or []), set(known))

    async def answer(self, base: _Base, *, on_audit: Callable[[str, str], None] | None,
                     on_progress: Callable[[int], None] | None) -> tuple[Video | None, dict[str, Any]]:
        """Wait for the turn to end, then fetch its new video (None when it has none)."""
        state = await self.pool.watch_turn_with_guardrail(
            self.session, base_agent_count=base.agents, base_attachments=base.attachments,
            timeout_s=max(5.0, self.deadline - time.monotonic()),
            on_audit=on_audit, on_progress=on_progress, on_tick=self.assert_active)
        if url := thread_path(state.get("url")):
            if self.slot.thread_url and thread_path(self.slot.thread_url) != url:
                raise EditV2Error(502, "MUSE_PAGE_LOST", "The Muse conversation changed during the turn.")
            self.slot.thread_url = "https://muse.ai" + url
        fresh = (state.get("attachments") or [])[base.attachments:]
        for item in reversed([a for a in fresh if a.get("hasVideo")]):
            video = await self._fetch(item)
            if video and video.sha256 not in base.known:
                return video, state
        links = (await self.session.evaluate(dom.LAST_BUBBLE_MEDIA, timeout=5.0) or {}).get("links") or []
        if url := BrowserDriver._pick_media_url([str(u) for u in links], "video"):
            video = await self._fetch({"src": url})
            if video and video.sha256 not in base.known:
                return video, state
        return None, state

    async def _fetch(self, item: dict[str, Any]) -> Video | None:
        src, dialog = str(item.get("src") or ""), False
        try:
            if item.get("lazyVideo") or not src:
                if not await self.session.evaluate(dom.open_video_card(int(item["idx"])), timeout=5.0):
                    return None
                dialog = True
                for _ in range(30):
                    shown = await self.session.evaluate(dom.DIALOG_VIDEO, timeout=5.0) or {}
                    if src := str(shown.get("src") or ""):
                        break
                    await asyncio.sleep(0.4)
            origin = BrowserDriver._media_origin(src)
            if origin is None:
                return None
            got = await self.session.evaluate(
                dom.fetch_as_base64(src, origin, MAX_RESULT_BYTES), await_promise=True, timeout=300.0) or {}
            if not got.get("ok") or not got.get("b64"):
                return None
            data = base64.b64decode(got["b64"])
            if data[4:8] != b"ftyp":
                return None
            return Video(data, hashlib.sha256(data).hexdigest())
        finally:
            if dialog:
                with contextlib.suppress(Exception):
                    await self.session.evaluate(dom.CLOSE_DIALOG, timeout=5.0)


def turn_files(asset_map: dict[str, dict[str, Any]], *, skill_pack: str | None, srt: str | None,
               logo: str | None, timeline: dict[str, Any], previous: dict[str, Any] | None,
               work_dir: Path) -> tuple[list[TurnFile], str]:
    """Files of a turn, and the timeline text for the prompt.

    Every name starts with input_: COMPOSER_FILES recognises an attachment by it.
    """
    files = []
    for aid, info in asset_map.items():
        path = Path(info["path"])
        if not path.is_file():
            raise EditV2Error(422, "INVALID_ASSET", f"Stored file of asset '{aid}' is missing.")
        if aid == skill_pack:
            name, role = f"input_skill_pack_{str(info['sha256'])[:8]}.zip", "skill pack"
        else:
            name = f"input_{aid}{path.suffix}"
            role = "subtitles" if aid == srt else "logo" if aid == logo else str(info["kind"])
        files.append(TurnFile(aid, path, name, role, str(info["sha256"]).lower()))
    if previous:
        files.append(TurnFile("previous:" + previous["sha256"], Path(previous["path"]),
                              f"input_previous_result_{previous['sha256'][:8]}.mp4",
                              "result of the previous turn", previous["sha256"]))
    text = json.dumps(timeline, ensure_ascii=False, separators=(",", ":"))
    if len(text) > 4000:  # a cut JSON is worse than none
        work_dir.mkdir(parents=True, exist_ok=True)
        path = work_dir / "timeline.json"
        path.write_text(text, encoding="utf-8")
        digest = hashlib.sha256(text.encode()).hexdigest()
        name = f"input_timeline_{digest[:8]}.json"
        files.append(TurnFile("timeline:" + digest, path, name, "timeline"))
        text = f'{{"see_attached_file":"{name}"}}'
    return files, text

"""Chat, image and video driver for the Gemini web app.

* Every account owns a browser profile and a DevTools port. The user signs in by hand in
  that window once; no cookie is ever copied out of the profile.
* Every request gets its own tab and its own new conversation, so two requests can never
  read each other's reply. The history is part of the prompt.
* Once the prompt has been sent it is never sent again: errors after that point are marked
  not retryable, because a silent retry would spend another message of the user's quota.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import logging
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image

from ...accounts.model import Account
from ...config import Settings
from ...core.video_trim import trim_ready, trim_video
from ...errors import (
    FeatureNotImplemented,
    InvalidRequest,
    UpstreamAuthError,
    UpstreamError,
    UpstreamQuotaError,
    UpstreamRefused,
    UpstreamTimeout,
)
from ..base import (
    ChatRequest,
    DriverCapabilities,
    ImageRequest,
    InputImage,
    MediaResult,
    MuseDriver,
    VideoRequest,
)
from ..browser.cdp import CDPError, CDPSession
from ..browser.chromium import ChromiumProcess, find_chromium
from ..browser.driver import SnapshotDeltas
from . import page
from .markdown import reply_to_markdown
from .usage import parse_usage

log = logging.getLogger(__name__)
T = TypeVar("T")

POLL_INTERVAL = 0.2
SIGN_IN_GRACE = 5.0
SETTLE = 0.5
NOTICED_WAIT = 3.0
SEND_WAIT = 60.0
QUOTA_WAIT = 20.0
# Only used when the page never flags the reply as complete.
SETTLED_SECONDS = 6.0
VIDEO_POLL = 2.0
VIDEO_USUAL_SECONDS = 90.0
VIDEO_MAX_BYTES = 300 * 1024 * 1024
IMAGE_USUAL_SECONDS = 40.0
IMAGE_MAX_BYTES = 40 * 1024 * 1024
VIDEO_RATIOS = ("16:9", "9:16")
VIDEO_SECONDS = 10
"""What Gemini makes whatever the prompt says; shorter videos are cut from it."""
_PROFILE_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LIMIT = re.compile(r"hạn mức|giới hạn|hết lượt|\blimit\b|quota", re.IGNORECASE)
# Read only when a tool answered without a video or an image.
_TOOL_LIMIT = re.compile(
    r"hạn mức|hết lượt|đạt (?:đến |tới )?giới hạn|ngày mai|quota|tomorrow|limit (?:reached|resets)"
    r"|(?:reached|hit) (?:your|the) .{0,40}limit", re.IGNORECASE)
_IMAGE_MIMES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
_BRAVE = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "BraveSoftware/Brave-Browser/Application/brave.exe",
    Path("C:/Program Files/BraveSoftware/Brave-Browser/Application/brave.exe"),
)


def _find_browser(configured: str) -> str:
    if not configured:
        for path in _BRAVE:
            if path.is_file():
                return str(path)
    return find_chromium(configured)


class GeminiBrowser(ChromiumProcess):
    """A visible window: the user signs in there and solves any verification."""

    def _chrome_args(self) -> list[str]:
        args = [
            self.executable,
            f"--remote-debugging-port={self.port}",
            "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1280,860",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--disable-features=CalculateNativeWinOcclusion",
        ]
        if self.proxy:
            args.append(f"--proxy-server={self.proxy}")
        return [*args, page.HOME]


def _sent(exc: UpstreamError) -> UpstreamError:
    exc.retryable = False
    return exc


def _video_quota(message: str) -> UpstreamQuotaError:
    exc = UpstreamQuotaError(message)
    exc.video_only = True
    return exc


def _image_quota(message: str) -> UpstreamQuotaError:
    exc = UpstreamQuotaError(message)
    exc.image_only = True
    return exc


def _full_size(src: str) -> str:
    """The page shows a reduced copy (``=s1024-rj``); ``=s0`` is the original."""
    if not (urlsplit(src).hostname or "").endswith(".googleusercontent.com"):
        return src
    return re.sub(r"=[\w-]*$", "", src) + "=s0"


def _image_result(data: bytes) -> MediaResult:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            width, height = img.size
            mime = _IMAGE_MIMES.get(img.format or "")
            if mime is None:
                out = io.BytesIO()
                img.save(out, "PNG")
                data, mime = out.getvalue(), "image/png"
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        message = "the file is not a readable image"
        raise UpstreamError(message) from exc
    return MediaResult(data=data, mime=mime, kind="image", width=width, height=height)


def _unsent(exc: UpstreamError) -> UpstreamError:
    """The gateway moves a video or image to another account only for codes that prove it was not sent."""
    if exc.code == "captcha_required":
        exc.retryable = False
    else:
        exc.code = "media_preflight_connection"
    return exc


def _chat_url(url: str) -> str:
    return url.split("?")[0]


class GeminiDriver(MuseDriver):
    name = "gemini"
    capabilities = DriverCapabilities(chat=True, chat_images=True, image=True, image_edit=True, video=True)

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        configured = settings.gemini_profiles_dir
        # Absolute: Chrome on Windows treats a relative --user-data-dir as its default profile.
        self._profiles_dir = (settings.data_dir / "gemini-profiles" if configured == Path()
                              else configured).resolve()
        self._browsers: dict[str, GeminiBrowser] = {}
        self._start_locks: dict[str, asyncio.Lock] = {}
        self._slots: dict[str, asyncio.Semaphore] = {}
        self._acks: set[asyncio.Task[None]] = set()

    async def shutdown(self) -> None:
        for browser in self._browsers.values():
            await browser.stop()
        self._browsers.clear()

    async def health(self) -> dict[str, Any]:
        async def _alive(k: str, b: GeminiBrowser) -> str | None:
            try:
                return k if await asyncio.wait_for(b.browser_ws_url(), timeout=1.0) else None
            except Exception:
                return None

        items = list(self._browsers.items())
        results = await asyncio.gather(*(_alive(k, b) for k, b in items))
        running = [k for k in results if k is not None]
        return {"driver": self.name, "ok": True, "open_browsers": running}

    # ---- browser ----
    def _browser(self, account: Account) -> GeminiBrowser:
        if browser := self._browsers.get(account.id):
            return browser
        profile = str(account.meta.get("profile", ""))
        port = account.meta.get("cdp_port")
        if not _PROFILE_NAME.fullmatch(profile) or not isinstance(port, int):
            message = f"account {account.id} has no valid Gemini profile"
            raise UpstreamAuthError(message)
        browser = GeminiBrowser(
            _find_browser(self.settings.gemini_browser_path), port,
            self._profiles_dir / profile,
            proxy=self.settings.browser_proxy, data_dir=self.settings.data_dir)
        self._browsers[account.id] = browser
        return browser

    async def open_window(self, account: Account) -> str:
        """Start the account's browser unless it is running; return its DevTools URL."""
        async with self._start_locks.setdefault(account.id, asyncio.Lock()):
            return await self._browser(account).start()

    async def close_window(self, account: Account) -> None:
        """Close the account's browser, so that nothing else attaches to it by its port."""
        async with self._start_locks.setdefault(account.id, asyncio.Lock()):
            browser = self._browser(account)
            if url := await browser.browser_ws_url():
                with contextlib.suppress(CDPError, OSError, TimeoutError, asyncio.TimeoutError):
                    control = await CDPSession.connect(url)
                    try:
                        await control.send("Browser.close", timeout=5)
                    finally:
                        await control.close()
            await browser.stop()
            self._browsers.pop(account.id, None)

    async def check(self, account: Account) -> None:
        """Raise unless the account can chat. Opens the page only; sends no message."""
        control, tab, target = await self._open_tab(account)
        try:
            await self._wait_ready(tab)
        except (CDPError, OSError) as exc:
            message = f"lost the Gemini tab: {exc or type(exc).__name__}"
            raise UpstreamError(message) from exc
        finally:
            await self._close_tab(control, tab, target)

    async def read_quota(self, account: Account) -> dict[str, Any]:
        """What is left on the account, and whether its video tool is locked. Sends no message."""
        slot = self._slots.setdefault(
            account.id, asyncio.Semaphore(max(1, self.settings.gemini_max_tabs)))
        async with slot:
            control, tab, target = await self._open_tab(account)
            try:
                await self._wait_ready(tab)
                found = await self._find_tool(tab, page.VIDEO_ITEM, time.monotonic() + QUOTA_WAIT)
                await tab.send("Page.navigate", {"url": page.USAGE})
                quota: dict[str, Any] = {}
                deadline = time.monotonic() + QUOTA_WAIT
                while time.monotonic() < deadline:
                    await asyncio.sleep(SETTLE)
                    with contextlib.suppress(CDPError):  # navigation replaced the document
                        quota = parse_usage(await tab.evaluate(page.USAGE_TEXT) or "", time.time())
                        if quota["used"] is not None and quota["week_used"] is not None:
                            break
            except (CDPError, OSError, TimeoutError) as exc:
                message = f"could not read the Gemini usage: {exc or type(exc).__name__}"
                raise UpstreamError(message) from exc
            finally:
                await self._close_tab(control, tab, target)
        # None when the menu did not answer: that says nothing about the quota.
        return {**quota, "video_locked": {"locked": True, "ok": False}.get(str(found))}

    async def _open_tab(self, account: Account) -> tuple[CDPSession, CDPSession, str]:
        try:
            control = await CDPSession.connect(await self.open_window(account))
            port = self._browser(account).port
        except (RuntimeError, OSError, ValueError) as exc:
            message = f"cannot start the Gemini browser: {exc}"
            raise UpstreamError(message) from exc
        target = ""
        try:
            created = await control.send(
                "Target.createTarget", {"url": "about:blank", "background": True})
            target = created["targetId"]
            tab = await CDPSession.connect(f"ws://127.0.0.1:{port}/devtools/page/{target}")
            # A minimised window is "hidden" and draws no frames: replies then stall and
            # menus never appear. A (tiny) screencast makes Chromium keep drawing the tab.
            await tab.send("Emulation.setFocusEmulationEnabled", {"enabled": True})
            await tab.send("Page.enable")
            self._keep_drawing(tab)
            await tab.send("Page.startScreencast", {
                "format": "jpeg", "quality": 1, "maxWidth": 64, "maxHeight": 64})
            await tab.send("Page.navigate", {"url": page.HOME})
        except BaseException as exc:
            await self._close_tab(control, None, target)
            if isinstance(exc, (CDPError, OSError, asyncio.TimeoutError)):
                message = f"cannot open a Gemini tab: {exc or type(exc).__name__}"
                raise UpstreamError(message) from exc
            raise
        return control, tab, target

    def _keep_drawing(self, tab: CDPSession) -> None:
        """Acknowledge screencast frames; Chromium stops drawing after a few unanswered ones."""

        async def ack(session_id: int) -> None:
            with contextlib.suppress(Exception):  # the tab may be closing
                await tab.send("Page.screencastFrameAck", {"sessionId": session_id})

        def on_frame(params: dict[str, Any]) -> None:
            task = asyncio.create_task(ack(params["sessionId"]))
            self._acks.add(task)
            task.add_done_callback(self._acks.discard)

        tab.on("Page.screencastFrame", on_frame)

    @staticmethod
    async def _close_tab(control: CDPSession, tab: CDPSession | None, target: str) -> None:
        if tab:
            with contextlib.suppress(CDPError, OSError, TimeoutError, asyncio.TimeoutError):
                await tab.send("Page.stopScreencast", timeout=2)
            await tab.close()
        with contextlib.suppress(CDPError, TimeoutError, asyncio.TimeoutError):
            if target:
                await control.send("Target.closeTarget", {"targetId": target}, timeout=5)
        await control.close()

    # ---- page steps, all before the prompt is sent ----
    async def _wait_ready(self, tab: CDPSession) -> None:
        started = time.monotonic()
        editor_at: float | None = None
        while time.monotonic() - started < self.settings.page_ready_timeout:
            try:
                st = await tab.evaluate(page.PAGE) or {}
            except CDPError:  # navigation replaced the document
                st = {}
            url = urlsplit(st.get("url", ""))
            if url.path.startswith("/sorry"):
                message = "Google asks for a verification (captcha); solve it in the Gemini window"
                raise UpstreamError(message, code="captcha_required")
            if url.hostname == "accounts.google.com":
                break
            if st.get("editor"):
                # The editor shows up before the page is wired; the upload field comes last.
                if st.get("account") and st.get("files"):
                    await asyncio.sleep(SETTLE)
                    return
                editor_at = editor_at or time.monotonic()
                if time.monotonic() - editor_at > SIGN_IN_GRACE:
                    if st.get("account"):
                        return
                    break
            await asyncio.sleep(POLL_INTERVAL)
        else:
            message = "the Gemini page did not become ready"
            raise UpstreamTimeout(message)
        message = "not signed in to Gemini; sign in in the Gemini window, then reset the account"
        raise UpstreamAuthError(message)

    async def _select_mode(self, tab: CDPSession, model: str) -> None:
        mode = page.MODES.get(model)
        if mode is None:
            message = f"unknown Gemini model '{model}'"
            raise InvalidRequest(message)
        result = await tab.evaluate(page.select_mode(mode), await_promise=True)
        if result == "ok":
            return
        if model == "gemini-web":
            # The default mode is what an account without a mode menu gets anyway.
            log.warning("gemini mode menu: %s; using the page's current mode", result)
            return
        message = f"model '{model}' is not offered by this Gemini account ({result})"
        raise UpstreamError(message)

    async def _attach(self, tab: CDPSession, images: list[InputImage]) -> None:
        if not images:
            return
        with tempfile.TemporaryDirectory(prefix="muse2api-gemini-") as tmp:
            files: list[str] = []
            for i, img in enumerate(images):
                ext = re.sub(r"\W", "", img.mime.split("/")[-1]) or "png"
                path = Path(tmp) / f"input_{i}.{ext}"
                await asyncio.to_thread(path.write_bytes, img.data)
                files.append(str(path))
            root = (await tab.send("DOM.getDocument", {"depth": 0}))["root"]["nodeId"]
            node = (await tab.send("DOM.querySelector", {
                "nodeId": root, "selector": page.FILE_INPUT})).get("nodeId")
            if not node:
                message = "Gemini page has no image upload field"
                raise UpstreamError(message)
            await tab.send("DOM.setFileInputFiles", {"nodeId": node, "files": files})
            deadline = time.monotonic() + SEND_WAIT
            # The files must outlive the upload.
            while time.monotonic() < deadline:
                await asyncio.sleep(0.5)
                if await tab.evaluate(page.ATTACHED) >= len(files) and not await tab.evaluate(page.UPLOADING):
                    return
        message = "the image upload to Gemini did not finish"
        raise UpstreamTimeout(message)

    async def _fill(self, tab: CDPSession, prompt: str) -> None:
        wanted = prompt.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        held = None
        for _ in range(3):
            held = await tab.evaluate(page.set_prompt(wanted), await_promise=True)
            deadline = time.monotonic() + NOTICED_WAIT
            # Text set before the page is wired is held but goes unnoticed: no send button.
            while not (noticed := await tab.evaluate(page.HAS_SEND)):
                if time.monotonic() > deadline:
                    break
                await asyncio.sleep(POLL_INTERVAL)
            if noticed:
                break
        if held is None or held.replace("\u00a0", " ").rstrip("\n") != wanted.replace("\u00a0", " "):
            message = (f"the Gemini input box does not hold the prompt "
                       f"({len(held or '')} of {len(wanted)} characters); nothing was sent")
            raise UpstreamError(message)

    async def _click_send(self, tab: CDPSession) -> None:
        deadline = time.monotonic() + SEND_WAIT
        while time.monotonic() < deadline:
            if await tab.evaluate(page.SEND) == "clicked":
                return
            await asyncio.sleep(POLL_INTERVAL)
        message = "the Gemini send button never became available; nothing was sent"
        raise UpstreamError(message)

    # ---- reply ----
    async def _poll_reply(self, tab: CDPSession, req: ChatRequest) -> AsyncIterator[str]:
        """Yield each new markdown snapshot of the reply until it is finished."""
        started = changed = time.monotonic()
        last = ""
        while not (req.cancel and req.cancel.is_set()):
            await asyncio.sleep(POLL_INTERVAL)
            st = await tab.evaluate(page.STATE)
            now = time.monotonic()
            text = reply_to_markdown(st["html"])
            if text and text != last:
                last, changed = text, now
                yield text
            if last and st["complete"]:
                return
            if last and not st["stopping"] and now - changed > SETTLED_SECONDS:
                log.warning("gemini reply never flagged complete; taking the settled text")
                return
            if not last and _LIMIT.search(st["notice"]):
                message = f"Gemini usage limit: {st['notice']}"
                raise UpstreamQuotaError(message)
            if not last and st["complete"]:
                message = "Gemini finished without a text reply"
                raise UpstreamError(message)
            if now - started > req.timeout or (
                    not last and now - started > req.first_token_timeout):
                shown = f"; the page shows: {st['notice']}" if st["notice"] else ""
                message = f"Gemini did not {'finish' if last else 'start'} the reply in time{shown}"
                raise UpstreamTimeout(message)

    async def _snapshots(self, account: Account, req: ChatRequest) -> AsyncIterator[str]:
        slot = self._slots.setdefault(
            account.id, asyncio.Semaphore(max(1, self.settings.gemini_max_tabs)))
        async with slot:
            control, tab, target = await self._open_tab(account)
            sent = False
            try:
                await self._wait_ready(tab)
                await self._attach(tab, req.images)
                await self._fill(tab, req.prompt)
                # The mode button only exists once the input box has content.
                await self._select_mode(tab, req.model)
                if req.cancel and req.cancel.is_set():
                    return
                sent = True  # set first: a click whose answer got lost may still have sent
                try:
                    await self._click_send(tab)
                except UpstreamError:
                    sent = False
                    raise
                async for text in self._poll_reply(tab, req):
                    yield text
            except UpstreamQuotaError:
                raise  # refused, so another account may still take the message
            except UpstreamError as exc:
                raise (_sent(exc) if sent else exc) from None
            except (CDPError, TimeoutError) as exc:
                message = f"lost the Gemini page: {exc or type(exc).__name__}"
                error = UpstreamError(message)
                raise (_sent(error) if sent else error) from exc
            finally:
                await self._close_tab(control, tab, target)

    async def chat_stream(self, account: Account, req: ChatRequest) -> AsyncIterator[str]:
        deltas = SnapshotDeltas()
        final = ""
        async with contextlib.aclosing(self._snapshots(account, req)) as snapshots:
            async for final in snapshots:
                if delta := deltas.feed(final):
                    yield delta
        rest = deltas.finish(final)
        if rest is None:
            log.warning("gemini reply was rewritten while streaming; the stream keeps the old text")
        elif rest:
            yield rest

    async def chat_complete(self, account: Account, req: ChatRequest) -> str:
        final = ""
        async for snapshot in self._snapshots(account, req):
            final = snapshot
        return final

    # ---- video and image ----
    async def _find_tool(self, tab: CDPSession, item: str, deadline: float) -> Any:
        """Pick the tool ``item`` selects: "ok", "locked", or something else when it is not there."""
        found: Any = None
        while time.monotonic() < deadline:
            await tab.evaluate(page.OPEN_TOOLS)
            await asyncio.sleep(SETTLE)
            found = await tab.evaluate(item)
            if isinstance(found, str):
                break
            if found:
                x, y = found
                for dx in (-15, 0):
                    await tab.send("Input.dispatchMouseEvent",
                                   {"type": "mouseMoved", "x": x + dx, "y": y}, timeout=10)
                await asyncio.sleep(SETTLE)
        return found

    async def _select_video(self, tab: CDPSession, ratio: str) -> None:
        # A browser that was only just started can take a while to answer these clicks.
        deadline = time.monotonic() + SEND_WAIT
        found = await self._find_tool(tab, page.VIDEO_ITEM, deadline)
        if found == "locked":
            message = "Gemini's video tool is locked for this account, most likely out of quota"
            raise _video_quota(message)
        if found != "ok":
            message = "this Gemini account does not offer the video tool; nothing was sent"
            raise UpstreamError(message)
        label = ""
        while time.monotonic() < deadline:
            await asyncio.sleep(SETTLE)
            intro = await tab.evaluate(page.VIDEO_INTRO)
            if intro in ("consent", "unknown"):
                message = ("Gemini shows a dialog about the video tool; "
                           "answer it in the Gemini window, then try again. Nothing was sent")
                raise UpstreamError(message)
            if intro == "none" and await tab.evaluate(page.VIDEO_ON):
                label = await tab.evaluate(page.select_ratio(ratio), await_promise=True)
                if ratio in label:
                    break
        if ratio not in label:
            message = f"could not select {ratio} in Gemini's video tool; nothing was sent"
            raise UpstreamError(message)

    async def _wait_video(self, tab: CDPSession, req: VideoRequest) -> str:
        started = time.monotonic()
        while True:
            await asyncio.sleep(VIDEO_POLL)
            st = await tab.evaluate(page.VIDEO_STATE)
            if st["src"]:
                return str(st["src"])
            said = st["text"] or st["notice"]
            if st["complete"] or (not st["text"] and _TOOL_LIMIT.search(st["notice"])):
                if _TOOL_LIMIT.search(said):
                    message = f"Gemini usage limit: {said}"
                    raise _video_quota(message)
                message = f"Gemini answered without a video: {said}"
                raise UpstreamRefused(message, code="video_not_generated")
            waited = time.monotonic() - started
            if waited > req.timeout:
                message = (f"the Gemini video was not ready in time; look at {_chat_url(st['url'])} "
                           "before asking again")
                raise UpstreamTimeout(message, code="media_submission_unknown")
            if req.on_progress:
                req.on_progress(min(90, 10 + int(80 * waited / VIDEO_USUAL_SECONDS)))

    async def _select_image(self, tab: CDPSession, ratio: str | None) -> None:
        deadline = time.monotonic() + SEND_WAIT
        while True:
            found = await self._find_tool(tab, page.IMAGE_ITEM, deadline)
            if found == "locked":
                message = "Gemini's image tool is locked for this account, most likely out of quota"
                raise _image_quota(message)
            if found not in ("ok", "on"):
                message = "this Gemini account does not offer the image tool; nothing was sent"
                raise UpstreamError(message)
            await asyncio.sleep(SETTLE)
            intro = await tab.evaluate(page.VIDEO_INTRO)
            if intro in ("consent", "unknown"):
                message = ("Gemini shows a dialog about the image tool; "
                           "answer it in the Gemini window, then try again. Nothing was sent")
                raise UpstreamError(message)
            if intro == "none" and (found == "on" or await tab.evaluate(page.IMAGE_ON)):
                break
            if time.monotonic() > deadline:
                message = "Gemini's image tool did not switch on; nothing was sent"
                raise UpstreamError(message)
        if ratio:
            # Not every account has this menu; the prompt names the ratio as well.
            label = await tab.evaluate(page.select_ratio(ratio), await_promise=True)
            if ratio not in label:
                log.info("no ratio menu for Gemini images; %s is asked for in the prompt only", ratio)

    async def _image_on(self, tab: CDPSession) -> bool:
        return (await tab.evaluate(page.IMAGE_ON)
                or await self._find_tool(tab, page.IMAGE_ITEM, time.monotonic() + NOTICED_WAIT) == "on")

    async def _wait_image(self, tab: CDPSession, req: ImageRequest) -> str:
        started = changed = time.monotonic()
        last: tuple[Any, ...] = ()
        while True:
            await asyncio.sleep(VIDEO_POLL)
            st = await tab.evaluate(page.IMAGE_STATE)
            now = time.monotonic()
            seen = (st["src"], st["pending"], st["complete"], st["stopping"], st["text"])
            if seen != last:
                last, changed = seen, now
            settled = now - changed >= SETTLED_SECONDS
            if st["src"] and (st["complete"] or (settled and not st["stopping"])):
                return str(st["src"])
            if not st["src"] and not st["text"] and _TOOL_LIMIT.search(st["notice"]):
                message = f"Gemini usage limit: {st['notice']}"
                raise _image_quota(message)
            # The image can be put into the reply a moment after its text is complete.
            if st["complete"] and not st["pending"] and settled:
                said = st["text"] or st["notice"]
                if _TOOL_LIMIT.search(said):
                    message = f"Gemini usage limit: {said}"
                    raise _image_quota(message)
                message = f"Gemini answered without an image: {said}"
                raise UpstreamRefused(message, code="image_not_generated")
            waited = now - started
            if waited > req.timeout:
                message = (f"the Gemini image was not ready in time; look at {_chat_url(st['url'])} "
                           "before asking again")
                raise UpstreamTimeout(message, code="media_submission_unknown")
            if req.on_progress:
                req.on_progress(min(90, 10 + int(80 * waited / IMAGE_USUAL_SECONDS)))

    async def _download(self, tab: CDPSession, src: str, kind: str = "video",
                        limit: int = VIDEO_MAX_BYTES) -> tuple[bytes, str]:
        """Fetch the file with the cookies the browser itself would send to each address."""
        agent = await tab.evaluate("navigator.userAgent")
        url = src
        async with httpx.AsyncClient(timeout=60, proxy=self.settings.browser_proxy or None,
                                     trust_env=False) as client:
            for _ in range(6):
                if urlsplit(url).scheme != "https":
                    break
                jar = (await tab.send("Network.getCookies", {"urls": [url]}))["cookies"]
                headers = {"User-Agent": agent, "Referer": "https://gemini.google.com/",
                           "Cookie": "; ".join(f"{c['name']}={c['value']}" for c in jar)}
                async with client.stream("GET", url, headers=headers) as res:
                    if res.is_redirect:
                        url = urljoin(url, res.headers["location"])
                        continue
                    mime = res.headers.get("content-type", "").split(";")[0].strip()
                    if res.status_code != 200 or not mime.startswith(f"{kind}/"):
                        message = f"HTTP {res.status_code}, {mime or 'no type'}"
                        raise UpstreamError(message)
                    data = bytearray()
                    async for chunk in res.aiter_bytes():
                        data += chunk
                        if len(data) > limit:
                            message = "the file is too large"
                            raise UpstreamError(message)
                    return bytes(data), mime
        message = "no downloadable address"
        raise UpstreamError(message)

    async def _get_image(self, tab: CDPSession, src: str) -> MediaResult:
        for url in dict.fromkeys((_full_size(src), src)):
            if urlsplit(url).scheme == "https":
                with contextlib.suppress(UpstreamError, httpx.HTTPError):
                    data, _ = await self._download(tab, url, "image", IMAGE_MAX_BYTES)
                    return await asyncio.to_thread(_image_result, data)
        try:
            encoded = await tab.evaluate(page.read_image(src), await_promise=True, timeout=60)
        except CDPError as exc:
            message = "the page could not read it either"
            raise UpstreamError(message) from exc
        return await asyncio.to_thread(_image_result, base64.b64decode(encoded or ""))

    async def _fetch(self, tab: CDPSession, kind: str, get: Callable[[], Awaitable[T]]) -> T:
        error: Exception | None = None
        for attempt in range(3):  # costs no quota, unlike asking again
            if attempt:
                await asyncio.sleep(2 * attempt)
            try:
                return await get()
            except (UpstreamError, httpx.HTTPError) as exc:
                error = exc
        where = _chat_url(await tab.evaluate("location.href"))
        # Never the exception of httpx itself: its text can hold the private address.
        reason = error if isinstance(error, UpstreamError) else type(error).__name__
        message = f"the Gemini {kind} is ready but could not be downloaded ({reason}); it is at {where}"
        raise UpstreamError(message, code="media_download_failed")

    async def generate_video(self, account: Account, req: VideoRequest) -> MediaResult:
        ratio = req.size or VIDEO_RATIOS[0]
        if ratio not in VIDEO_RATIOS:
            message = "Gemini video supports 16:9 and 9:16 only"
            raise InvalidRequest(message, code="invalid_ratio")
        cut = req.duration if req.duration and req.duration < VIDEO_SECONDS else None
        prompt = req.prompt
        if cut:
            if not await asyncio.to_thread(trim_ready):
                message = "ffmpeg is needed for a video shorter than 10 seconds; nothing was sent"
                raise FeatureNotImplemented(message)
            unit = "second" if cut == 1 else "seconds"
            prompt += f"\n\nThe whole action must happen within the first {cut} {unit} of the video."
        images = [InputImage(r.data, r.mime) for r in req.references]
        if req.first_frame:
            images.insert(0, req.first_frame)

        async def choose(tab: CDPSession) -> None:
            await self._select_video(tab, ratio)

        async def still_on(tab: CDPSession) -> bool:
            return bool(await tab.evaluate(page.VIDEO_ON))

        async def collect(tab: CDPSession) -> MediaResult:
            src = await self._wait_video(tab, req)
            data, mime = await self._fetch(tab, "video", lambda: self._download(tab, src))
            if cut:
                data = await asyncio.to_thread(trim_video, data, cut)
            return MediaResult(data=data, mime=mime, kind="video")

        return await self._generate(account, req, "video", prompt, images, choose, still_on, collect)

    async def generate_image(self, account: Account, req: ImageRequest) -> list[MediaResult]:
        prompt = f"{req.prompt}\n\nImage aspect ratio: {req.size}." if req.size else req.prompt

        async def choose(tab: CDPSession) -> None:
            await self._select_image(tab, req.size)

        async def collect(tab: CDPSession) -> MediaResult:
            src = await self._wait_image(tab, req)
            return await self._fetch(tab, "image", lambda: self._get_image(tab, src))

        try:
            return [await self._generate(account, req, "image", prompt, req.reference_images,
                                         choose, self._image_on, collect)]
        except (UpstreamQuotaError, UpstreamAuthError) as exc:
            exc.acceptance = "not_created"  # sign-in is checked before sending; a quota refusal makes nothing
            raise

    async def _generate(self, account: Account, req: ImageRequest | VideoRequest, kind: str, prompt: str,
                        images: list[InputImage], choose: Callable[[CDPSession], Awaitable[None]],
                        still_on: Callable[[CDPSession], Awaitable[bool]],
                        collect: Callable[[CDPSession], Awaitable[MediaResult]]) -> MediaResult:
        """Send ``prompt`` once with a tool switched on, then collect what it made."""

        def unsent(exc: UpstreamError) -> UpstreamError:
            if kind == "image":
                exc.acceptance = "not_created"
            return _unsent(exc)

        slot = self._slots.setdefault(
            account.id, asyncio.Semaphore(max(1, self.settings.gemini_max_tabs)))
        async with slot:
            tab: CDPSession | None = None
            control: CDPSession | None = None
            target, sent = "", False
            try:
                control, tab, target = await self._open_tab(account)
                await self._wait_ready(tab)
                await choose(tab)
                await self._attach(tab, images)
                await self._fill(tab, prompt)
                if not await still_on(tab):
                    message = f"Gemini's {kind} tool switched itself off; nothing was sent"
                    raise UpstreamError(message)
                if req.cancel and req.cancel.is_set():
                    raise asyncio.CancelledError
                sent = True
                try:
                    await self._click_send(tab)
                except UpstreamError:
                    sent = False
                    raise
                if req.on_progress:
                    req.on_progress(10)
                return await collect(tab)
            except (UpstreamQuotaError, UpstreamAuthError):
                raise  # nothing was generated, so another account may still take it
            except UpstreamError as exc:
                raise (_sent(exc) if sent else unsent(exc)) from None
            except (CDPError, OSError, TimeoutError) as exc:
                if not sent:
                    message = f"lost the Gemini page: {exc or type(exc).__name__}"
                    raise unsent(UpstreamError(message)) from exc
                message = "lost the Gemini page after sending; look in Gemini's history before asking again"
                raise _sent(UpstreamTimeout(message, code="media_submission_unknown")) from exc
            finally:
                if tab is not None and control is not None:
                    await self._close_tab(control, tab, target)

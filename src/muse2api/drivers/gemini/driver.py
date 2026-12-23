"""Chat driver for the Gemini web app.

* Every account owns a browser profile and a DevTools port. The user signs in by hand in
  that window once; no cookie is ever copied out of the profile.
* Every request gets its own tab and its own new conversation, so two requests can never
  read each other's reply. The history is part of the prompt.
* Once the prompt has been sent it is never sent again: errors after that point are marked
  not retryable, because a silent retry would spend another message of the user's quota.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ...accounts.model import Account
from ...config import Settings
from ...errors import (
    InvalidRequest,
    UpstreamAuthError,
    UpstreamError,
    UpstreamQuotaError,
    UpstreamTimeout,
)
from ..base import ChatRequest, DriverCapabilities, InputImage, MuseDriver
from ..browser.cdp import CDPError, CDPSession
from ..browser.chromium import ChromiumProcess, find_chromium
from ..browser.driver import SnapshotDeltas
from . import page
from .markdown import reply_to_markdown

log = logging.getLogger(__name__)

POLL_INTERVAL = 0.2
SIGN_IN_GRACE = 5.0
SETTLE = 0.5
NOTICED_WAIT = 3.0
SEND_WAIT = 60.0
# Only used when the page never flags the reply as complete.
SETTLED_SECONDS = 6.0
_PROFILE_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LIMIT = re.compile(r"hạn mức|giới hạn|hết lượt|\blimit\b|quota", re.IGNORECASE)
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


class GeminiDriver(MuseDriver):
    name = "gemini"
    capabilities = DriverCapabilities(chat=True, chat_images=True)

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
        running = [k for k, b in self._browsers.items() if await b.browser_ws_url()]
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
                if await tab.evaluate(page.ATTACHED) and not await tab.evaluate(page.UPLOADING):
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
            except (CDPError, TimeoutError, asyncio.TimeoutError) as exc:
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

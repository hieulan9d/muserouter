"""On-Demand Headless Chromium Context Pool & Layer 2B DOM Watcher for Muse Edit Pro V3.2.

Strictly isolated from Shared Creative Pool (:19210 / :18610):
- Dedicated CDP port (default 19225) and profile directory (data/edit-browser-profile).
- Never kills external or user browser processes; only manages its own spawned child PID.
- Per-(account_ref, lease_ref, generation) BrowserContext isolation with MAX_TABS=6,
  LRU idle eviction, Fair FIFO waiting queue, and 240s Idle Reaper.
- Real-time 250ms DOM Watcher blocking generative AI tools (GENERATIVE_TOOL_BLOCKED).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import subprocess
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

from ..core.image_checks import account_limit
from ..drivers.browser import dom
from ..drivers.browser.cdp import CDPError, CDPSession
from ..drivers.browser.chromium import find_chromium
from ..net.proxy import ProxyConfigError, ProxyRelay, TunnelError, check_tunnel, parse_proxy
from .generation_guard import inspect_dom_snapshot_for_guardrail
from .models import GENERATION_BLOCKED_MESSAGE, EditV2Error

log = logging.getLogger(__name__)

TEXT_ONLY_SETTLE_S = 45.0

DOM_WATCHER_SCAN_JS = r"""(() => {
  const approvals = [...document.querySelectorAll('[data-testid="hatch-inline-approval-card"]')].map((c, idx) => ({
    idx,
    text: (c.innerText || c.getAttribute('aria-label') || '').slice(0, 2000),
  }));
  const bubbles = [...document.querySelectorAll('div[class*="hatch-agent-bubble-bg"]')];
  const lastBubble = bubbles.length ? bubbles[bubbles.length - 1] : null;
  // What Muse does, one entry for each step, button, code or busy label of the last answers.
  // Our own request (it names every forbidden tool), the composer and the side bar are left out.
  const STEP = '[data-testid*="tool" i]:not([data-testid*="toolbar" i],[data-testid*="tooltip" i]),[data-testid*="step" i],[data-testid*="task" i],[data-testid*="subagent" i],[role="status"]';
  const BUBBLE = 'div[class*="hatch-agent-bubble-bg"]';
  const SKIP = 'form,nav,aside,header,footer,[data-testid^="hatch-chat-attachment-presentation-"],[data-testid="hatch-inline-approval-card"]';
  const words = e => (e.innerText || e.getAttribute('aria-label') || '').trim();
  const before = e => bubbles.filter(b => b.contains(e) ||
    (b.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING)).length;
  const toolCards = [...document.querySelectorAll(STEP + ',button,[role="button"],code,[role="progressbar"],[aria-busy="true"]')]
    .slice(-200)
    .filter(e => !e.closest(SKIP) && (e.closest(BUBBLE) || (e.closest(STEP) && !e.closest(STEP).querySelector(BUBBLE))))
    .slice(-60)
    .map(e => {
      const step = e.closest(STEP);
      const busy = e.matches('[role="progressbar"],[aria-busy="true"]');
      const code = e.tagName === 'CODE' && !step && !e.closest('button,[role="button"]');
      let around = words(step || e.parentElement || e);
      if (!step && !code && around.length > 300) around = '';  // the whole answer, not this step
      const text = words(e) || (busy ? around.slice(0, 300) : '');
      return {text: text.slice(0, 1000), around: around.slice(0, 2000), agentsBefore: before(e), prose: code};
    })
    .filter(c => c.text && !c.text.includes('SYSTEM_EDIT_GUARDRAIL') && !c.around.includes('SYSTEM_EDIT_GUARDRAIL'));
  const answers = bubbles.slice(-4).map((b, i, last) => ({
    text: (b.innerText || '').slice(-4000), agentsBefore: bubbles.length - last.length + i + 1}));
  const visible = e => e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const stops = [...document.querySelectorAll('button[aria-label*="Stop" i]')].filter(visible);
  const stopBtn = stops.length > 0;
  const spinners = [...document.querySelectorAll('[role=progressbar],[aria-busy=true],.animate-spin')]
    .filter(e => visible(e) && !e.closest('form') && !(window.__museOldSpinners && window.__museOldSpinners.has(e)));
  const subagentWorking = spinners.length > 0;
  // What looks busy, by markup only: never the text of a conversation.
  const mark = e => e.tagName.toLowerCase() + '.' + String(e.getAttribute('class') || '').slice(0, 60) + ' in ' +
    ((e.closest('[data-testid]') || {getAttribute: () => '-'}).getAttribute('data-testid') || '-') + '/' +
    ((e.closest('nav,aside,main,header,footer') || {tagName: '-'}).tagName.toLowerCase());
  const busyMarks = [...stops.map(e => 'stop ' + mark(e)), ...spinners.map(e => 'spin ' + mark(e))].slice(0, 4);
  const atts = [...document.querySelectorAll('[data-testid^="hatch-chat-attachment-presentation-"]')].map((a, idx) => {
    const v = a.querySelector('video');
    const link = a.querySelector('a[href]');
    const wrap = a.querySelector('[data-hatch-video-wrapper]');
    return {
      idx,
      agentsBefore: before(a),
      hasVideo: !!v || !!wrap,
      lazyVideo: !v && !!wrap,
      src: v ? (v.currentSrc || v.src || '') : (link ? (link.href || '') : ''),
    };
  });
  return {
    url: location.href,
    agentCount: bubbles.length,
    lastText: lastBubble ? (lastBubble.innerText || '').trim() : '',
    approvals,
    toolCards,
    answers,
    generating: stopBtn,
    subagentWorking,
    busyMarks,
    attachments: atts,
  };
})()"""

# Spinners that turn while nothing is asked (a side bar, old media) say nothing about a new turn.
DOM_IGNORE_OLD_SPINNERS_JS = r"""(() => {
  window.__museOldSpinners = new WeakSet(
    document.querySelectorAll('[role=progressbar],[aria-busy=true],.animate-spin'));
  return true;
})()"""

DOM_CLICK_DENY_AND_STOP_JS = r"""(() => {
  let denied = 0;
  for (const card of document.querySelectorAll('[data-testid="hatch-inline-approval-card"]')) {
    const btn = [...card.querySelectorAll('button,[role=button]')]
      .find(b => /^(deny|reject|cancel|decline|don.t allow|từ chối|không cho phép|hủy|huỷ)$/i.test((b.innerText || '').trim()));
    if (btn && !btn.disabled) { btn.click(); denied++; }
  }
  let stopped = false;
  const stop = document.querySelector('button[aria-label*="Stop" i]');
  if (stop && !stop.disabled) { stop.click(); stopped = true; }
  return {denied, stopped};
})()"""

DOM_DENY_PUBLIC_SHARE_JS = r"""(() => {
  let denied = 0;
  for (const card of document.querySelectorAll('[data-testid="hatch-inline-approval-card"]')) {
    const txt = (card.innerText || card.getAttribute('aria-label') || '');
    if (/muse\.ai\/files|share\s+publicly|public\s+link|publish/i.test(txt)) {
      const btn = [...card.querySelectorAll('button,[role=button]')]
        .find(b => /^(deny|reject|cancel|decline|don.t allow|từ chối|không cho phép|hủy|huỷ)$/i.test((b.innerText || '').trim()));
      if (btn && !btn.disabled) { btn.click(); denied++; }
    }
  }
  return denied;
})()"""


@dataclass
class ContextLeaseSlot:
    key: tuple[str, str, int]  # (account_ref, lease_ref, generation)
    context_id: str
    target_id: str
    busy: bool = True
    idle_since: float = 0.0
    project_id: str | None = None  # the project whose thread this tab shows
    thread_url: str | None = None
    attached_assets: set[str] = field(default_factory=set)
    session: Any = None


class CDPBackend(Protocol):
    async def health_check(self) -> bool: ...
    async def create_context(self, key: tuple[str, str, int], cookies: dict[str, str], proxy_url: str | None) -> tuple[str, str, Any]: ...
    async def dispose_context(self, context_id: str, target_id: str, session: Any) -> None: ...


class RealCDPBackend:
    """Real CDP backend speaking to an isolated Headless Chromium instance on MUSE2API_EDIT_CDP_PORT."""

    def __init__(
        self,
        *,
        cdp_port: int = 19225,
        profile_dir: Path,
        headless: bool = True,
        chromium_path: str = "",
    ) -> None:
        self.cdp_port = cdp_port
        self.profile_dir = Path(profile_dir)
        self.headless = headless
        self.chromium_path = chromium_path
        self._proc: subprocess.Popen[bytes] | None = None
        self._browser_session: CDPSession | None = None
        self._relays: dict[str, ProxyRelay] = {}  # context id -> its way out

    async def _browser_ws_url(self) -> str | None:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                r = await client.get(f"http://127.0.0.1:{self.cdp_port}/json/version")
                if r.status_code == 200:
                    return str(r.json().get("webSocketDebuggerUrl") or "") or None
        except Exception:
            return None
        return None

    async def ensure_started(self) -> bool:
        if await self._browser_ws_url():
            return True
        try:
            exe = find_chromium(self.chromium_path)
        except Exception:
            return False
        if not exe:
            return False
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            str(exe),
            f"--remote-debugging-port={self.cdp_port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--window-size=1440,1080",
        ]
        if self.headless:
            args.insert(1, "--headless=new")
        args.append("about:blank")
        self._proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for _ in range(30):
            await asyncio.sleep(0.3)
            if await self._browser_ws_url():
                return True
        return False

    async def _get_browser(self) -> CDPSession:
        ws = await self._browser_ws_url()
        if not ws:
            raise EditV2Error(503, "EXECUTOR_UNAVAILABLE", f"Edit CDP browser on port {self.cdp_port} is not reachable.")
        if self._browser_session is None or self._browser_session.closed:
            self._browser_session = await CDPSession.connect(ws)
        return self._browser_session

    async def health_check(self) -> bool:
        ws = await self._browser_ws_url()
        if not ws:
            return False
        try:
            sess = await self._get_browser()
            ver = await sess.send("Browser.getVersion", timeout=3.0)
            return isinstance(ver, dict) and bool(ver.get("product"))
        except Exception:
            return False

    async def create_context(
        self,
        key: tuple[str, str, int],
        cookies: dict[str, str],
        proxy_url: str | None,
    ) -> tuple[str, str, Any]:
        browser = await self._get_browser()
        params: dict[str, Any] = {"disposeOnDetach": False}
        relay: ProxyRelay | None = None
        if proxy_url:
            # Chromium takes no password in a proxy address, so the relay logs in. A dead
            # proxy ends the turn here: the account must never go out through another IP.
            try:
                address = parse_proxy(proxy_url)
                await check_tunnel(address, "muse.ai")
            except (TunnelError, ProxyConfigError) as exc:
                raise EditV2Error(502, "MUSE_PROXY_FAILED", f"The account's proxy failed: {exc}", retryable=True) from None
            relay = ProxyRelay(address)
            params["proxyServer"] = await relay.start()
        context_id = target_id = ""
        session: CDPSession | None = None
        try:
            ctx = await browser.send("Target.createBrowserContext", params, timeout=10.0)
            context_id = str(ctx["browserContextId"])
            if relay:
                self._relays[context_id] = relay
            target_id = await self._new_target(browser, context_id)
            session = await self._open_page(target_id, cookies)
        except BaseException:
            if context_id:
                await self.dispose_context(context_id, target_id, session)
            elif relay:
                await relay.close()
            raise
        return context_id, target_id, session

    async def _new_target(self, browser: CDPSession, context_id: str) -> str:
        tgt = await browser.send(
            "Target.createTarget",
            {"url": "about:blank", "browserContextId": context_id, "newWindow": True},
            timeout=10.0,
        )
        return str(tgt["targetId"])

    async def _open_page(self, target_id: str, cookies: dict[str, str]) -> CDPSession:
        """A blank signed-in page. The turn opens the thread it needs."""
        async with httpx.AsyncClient(timeout=5.0) as client:
            pages = (await client.get(f"http://127.0.0.1:{self.cdp_port}/json")).json()
        page_ws = next((p.get("webSocketDebuggerUrl") for p in pages if p.get("id") == target_id), None)
        if not page_ws:
            raise EditV2Error(503, "EXECUTOR_UNAVAILABLE", "Failed to locate CDP target WebSocket.")
        session = await CDPSession.connect(page_ws)
        await session.send("Page.enable", timeout=5.0)
        await session.send("Network.enable", timeout=5.0)
        await session.send("DOM.enable", timeout=5.0)
        with contextlib.suppress(Exception):
            await session.send("Emulation.setFocusEmulationEnabled", {"enabled": True}, timeout=3.0)
            await session.send("Page.setWebLifecycleState", {"state": "active"}, timeout=3.0)
        for name, val in (cookies or {}).items():
            if not name or not val:
                continue
            cookie = {"name": name, "value": str(val), "domain": ".muse.ai", "path": "/", "secure": True, "httpOnly": True}
            if name.startswith("__Host-"):  # Chromium drops these when they carry a Domain
                del cookie["domain"]
                cookie["url"] = "https://muse.ai/"
            await session.send("Network.setCookie", cookie, timeout=5.0)
        return session

    async def dispose_context(self, context_id: str, target_id: str, session: Any) -> None:
        if session is not None:
            with contextlib.suppress(Exception):
                await session.close()
        with contextlib.suppress(Exception):
            browser = await self._get_browser()
            if target_id:
                await browser.send("Target.closeTarget", {"targetId": target_id}, timeout=5.0)
            await browser.send("Target.disposeBrowserContext", {"browserContextId": context_id}, timeout=5.0)
        if relay := self._relays.pop(context_id, None):
            await relay.close()

    async def shutdown(self) -> None:
        while self._relays:
            await self._relays.popitem()[1].close()
        if self._browser_session is not None:
            with contextlib.suppress(Exception):
                await self._browser_session.close()
            self._browser_session = None
        if self._proc is not None and self._proc.poll() is None:
            # Strictly terminate ONLY our own spawned child process, never any other browser!
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None


class EditSandboxBrowserPool:
    """On-demand Headless Chromium Context Pool with MAX_TABS=6, Fair FIFO Queue, and 240s Idle Reaper."""

    def __init__(
        self,
        *,
        backend: CDPBackend,
        max_tabs: int = 6,
        idle_ttl_sec: float = 240.0,
        reaper_interval_sec: float = 15.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.backend = backend
        self.max_tabs = max(1, int(max_tabs))
        self.idle_ttl_sec = float(idle_ttl_sec)
        self.reaper_interval_sec = float(reaper_interval_sec)
        self.clock = clock
        self._lock = asyncio.Lock()
        self._slots: dict[tuple[str, str, int], ContextLeaseSlot] = {}
        self._waiters: deque[asyncio.Future[None]] = deque()
        self._start_lock = asyncio.Lock()
        self._start_after = 0.0
        self._reaper_task: asyncio.Task[None] | None = None
        self.disposed_contexts: list[str] = []

    def start_reaper(self) -> None:
        if self._reaper_task is None or self._reaper_task.done():
            self._reaper_task = asyncio.create_task(self._reaper_loop())

    async def shutdown(self) -> None:
        if self._reaper_task is not None:
            self._reaper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper_task
            self._reaper_task = None
        async with self._lock:
            slots = list(self._slots.values())
            self._slots.clear()
        for slot in slots:
            await self._dispose_slot(slot)
        if hasattr(self.backend, "shutdown"):
            await self.backend.shutdown()  # type: ignore[attr-defined]

    async def health_check(self) -> bool:
        return await self.backend.health_check()

    async def ensure_ready(self) -> bool:
        """Healthy, starting our own browser when nothing answers (at most once a minute)."""
        if await self.health_check():
            return True
        start = getattr(self.backend, "ensure_started", None)
        if start is None:
            return False
        async with self._start_lock:
            if time.monotonic() < self._start_after:
                return await self.health_check()
            self._start_after = time.monotonic() + 60
            return bool(await start()) and await self.health_check()

    @property
    def active_count(self) -> int:
        return len(self._slots)

    def _notify_next_waiter(self) -> None:
        while self._waiters:
            fut = self._waiters.popleft()
            if not fut.done():
                fut.set_result(None)
                return

    async def _dispose_slot(self, slot: ContextLeaseSlot) -> None:
        await self.backend.dispose_context(slot.context_id, slot.target_id, slot.session)
        self.disposed_contexts.append(slot.context_id)

    async def acquire(
        self,
        *,
        account_ref: str,
        lease_ref: str,
        generation: int,
        cookies: dict[str, str],
        proxy_url: str | None = None,
    ) -> ContextLeaseSlot:
        """Acquire or reuse an isolated BrowserContext for (account_ref, lease_ref, generation).

        - Warm reuse if same key is already open and idle.
        - LRU eviction of oldest idle context if at max_tabs.
        - Fair FIFO queue wait if all max_tabs contexts are busy.
        """
        key = (account_ref, lease_ref, int(generation))
        while True:
            evict_slot: ContextLeaseSlot | None = None
            wait_fut: asyncio.Future[None] | None = None
            async with self._lock:
                existing = self._slots.get(key)
                if existing is not None and not existing.busy and getattr(existing.session, "closed", False):
                    evict_slot = self._slots.pop(key)  # its page died; open a new one in the same place
                    self._slots[key] = ContextLeaseSlot(key=key, context_id="__creating__", target_id="", busy=True)
                    break
                if existing is not None and not existing.busy:
                    existing.busy = True
                    existing.idle_since = 0.0
                    return existing
                if existing is None:
                    if len(self._slots) < self.max_tabs:
                        # Reserve placeholder before releasing lock for I/O
                        placeholder = ContextLeaseSlot(key=key, context_id="__creating__", target_id="", busy=True)
                        self._slots[key] = placeholder
                        break
                    # Check for LRU idle slot to evict immediately
                    idle_slots = [s for s in self._slots.values() if not s.busy]
                    if idle_slots:
                        evict_slot = min(idle_slots, key=lambda s: s.idle_since)
                        self._slots.pop(evict_slot.key, None)
                        placeholder = ContextLeaseSlot(key=key, context_id="__creating__", target_id="", busy=True)
                        self._slots[key] = placeholder
                        break
                # All max_tabs slots are busy -> enqueue Fair FIFO waiter
                wait_fut = asyncio.get_running_loop().create_future()
                self._waiters.append(wait_fut)

            if wait_fut is not None:
                try:
                    await wait_fut
                except asyncio.CancelledError:
                    if wait_fut.done() and not wait_fut.cancelled():
                        self._notify_next_waiter()  # do not swallow the turn of the next one
                    raise

        try:
            if evict_slot is not None:
                await self._dispose_slot(evict_slot)
            ctx_id, tgt_id, session = await self.backend.create_context(key, cookies, proxy_url)
        except BaseException:  # also a cancelled job: a placeholder must never stay behind
            async with self._lock:
                self._slots.pop(key, None)
                self._notify_next_waiter()
            raise

        async with self._lock:
            slot = self._slots.get(key)
            if slot is None:
                # Disposed while creating (e.g. concurrent revoke/suspend)
                await self.backend.dispose_context(ctx_id, tgt_id, session)
                raise EditV2Error(410, "GENERATION_REVOKED", "Lease revoked while opening sandbox context.")
            slot.context_id = ctx_id
            slot.target_id = tgt_id
            slot.session = session
            slot.busy = True
            return slot

    async def release(self, key: tuple[str, str, int], *, thread_url: str | None = None) -> None:
        """Mark context idle (kept warm for IDLE_TTL_SEC=240s) and wake next FIFO waiter."""
        async with self._lock:
            slot = self._slots.get(key)
            if slot is not None:
                slot.busy = False
                slot.idle_since = self.clock()
                if thread_url:
                    slot.thread_url = thread_url
            self._notify_next_waiter()

    async def dispose_lease_context(self, account_ref: str, lease_ref: str, generation: int) -> bool:
        """Immediately close and dispose the BrowserContext on suspend, revoke, or cleanup."""
        key = (account_ref, lease_ref, int(generation))
        async with self._lock:
            slot = self._slots.pop(key, None)
            self._notify_next_waiter()
        if slot is None or slot.context_id == "__creating__":
            return False
        await self._dispose_slot(slot)
        return True

    async def reap_idle_once(self) -> int:
        """Close all idle contexts whose idle time >= idle_ttl_sec."""
        now = self.clock()
        to_evict: list[ContextLeaseSlot] = []
        async with self._lock:
            for key, slot in list(self._slots.items()):
                if not slot.busy and slot.idle_since > 0 and (now - slot.idle_since) >= self.idle_ttl_sec:
                    to_evict.append(self._slots.pop(key))
            if to_evict:
                self._notify_next_waiter()
        for slot in to_evict:
            await self._dispose_slot(slot)
        return len(to_evict)

    async def _reaper_loop(self) -> None:
        while True:
            await asyncio.sleep(self.reaper_interval_sec)
            try:
                reaped = await self.reap_idle_once()
                if reaped:
                    log.info("EditSandboxBrowserPool reaped %d idle context(s)", reaped)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("EditSandboxBrowserPool reaper tick failed")

    async def attach_files_cdp(self, session: CDPSession, file_paths: list[Path]) -> None:
        """Attach local files directly via CDP DOM.setFileInputFiles (no JS Base64 bloat)."""
        doc = await session.send("DOM.getDocument", {"depth": -1}, timeout=10.0)
        root_id = doc["root"]["nodeId"]
        node = await session.send("DOM.querySelector", {"nodeId": root_id, "selector": 'input[type="file"]'}, timeout=10.0)
        node_id = node.get("nodeId")
        if not node_id:
            raise EditV2Error(502, "EXECUTOR_UNAVAILABLE", "File input not found on Muse Web page.")
        await session.send(
            "DOM.setFileInputFiles",
            {"nodeId": node_id, "files": [str(p.resolve()) for p in file_paths]},
            timeout=30.0,
        )

    async def scan(self, session: CDPSession) -> dict[str, Any]:
        return await session.evaluate(DOM_WATCHER_SCAN_JS, timeout=5.0) or {}

    @staticmethod
    async def _stop_generation(session: CDPSession) -> None:
        """Deny and stop until there is nothing left to click: one click may come too early."""
        for _ in range(6):
            with contextlib.suppress(Exception):
                done = await session.evaluate(DOM_CLICK_DENY_AND_STOP_JS, timeout=5.0) or {}
                if not done.get("denied") and not done.get("stopped"):
                    return
            await asyncio.sleep(0.25)

    async def watch_turn_with_guardrail(
        self,
        session: CDPSession,
        *,
        base_agent_count: int,
        base_attachments: int = 0,
        timeout_s: float = 420.0,
        on_audit: Callable[[str, str], None] | None = None,
        on_progress: Callable[[int], None] | None = None,
        on_tick: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """250ms DOM Watcher enforcing Layer 2B (GENERATIVE_TOOL_BLOCKED + auto-Deny public share).

        The turn is over after 4 quiet seconds when it brought a video, and after
        TEXT_ONLY_SETTLE_S without one: Muse pauses between its steps.
        """
        started = time.monotonic()
        last_text = ""
        stable = 0
        last_seen = started
        next_tick = started
        asked_since: float | None = None
        while time.monotonic() - started < timeout_s:
            await asyncio.sleep(0.25)
            if on_tick and time.monotonic() >= next_tick:
                next_tick = time.monotonic() + 1.0
                on_tick()  # raises when the job was cancelled or the lease revoked
            try:
                snap = await self.scan(session)
                last_seen = time.monotonic()
            except (CDPError, ConnectionError, TimeoutError) as exc:
                if session.closed or time.monotonic() - last_seen > 60:
                    raise EditV2Error(502, "MUSE_PAGE_LOST", "Lost the Muse page while it was working.") from exc
                continue
            violation, detail = inspect_dom_snapshot_for_guardrail(snap, base_agent_count=base_agent_count)
            if violation == "generative":
                await self._stop_generation(session)
                if on_audit:
                    on_audit("GENERATIVE_TOOL_BLOCKED", detail)
                raise EditV2Error(
                    422,
                    "GENERATIVE_TOOL_BLOCKED",
                    GENERATION_BLOCKED_MESSAGE,
                    details={"detected": detail},
                )
            if violation == "public_share":
                with contextlib.suppress(Exception):
                    await session.evaluate(DOM_DENY_PUBLIC_SHARE_JS, timeout=5.0)
                stable = 0
                continue
            if snap.get("approvals"):
                # Nobody answers here. Denied, the agent carries on with what it may do.
                asked_since = asked_since or time.monotonic()
                if time.monotonic() - asked_since >= 5:
                    asked_since = None
                    with contextlib.suppress(Exception):
                        await session.evaluate(dom.DENY_APPROVALS, timeout=5.0)
                stable = 0
                continue
            asked_since = None

            if on_progress:
                pct = min(78, 45 + int(33 * (time.monotonic() - started) / max(30.0, timeout_s * 0.5)))
                on_progress(pct)

            if snap.get("agentCount", 0) <= base_agent_count:
                continue
            txt = str(snap.get("lastText") or "")
            if txt != last_text:
                last_text = txt
                stable = 0
                continue
            if not snap.get("generating") and not snap.get("subagentWorking"):
                stable += 1
                if stable < 16:  # 4s stable at 250ms polling
                    continue
                if account_limit(txt):
                    raise EditV2Error(429, "MUSE_QUOTA_EXHAUSTED", "The Muse account has no usage left.")
                delivered = any(a.get("hasVideo") and a.get("agentsBefore", 0) > base_agent_count
                                for a in (snap.get("attachments") or [])[base_attachments:])
                if delivered or stable * 0.25 >= TEXT_ONLY_SETTLE_S:
                    return snap
            else:
                stable = 0
        raise EditV2Error(504, "MUSE_TIMEOUT", "Timed out waiting for Muse Sandbox VM output.")

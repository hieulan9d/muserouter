"""Browser driver: operates the muse.ai web client in headless Chromium over CDP.

Design notes
------------
* One Chromium process; each account gets its own *browser context* (isolated
  cookie jar), so switching accounts never requires clearing cookies.
* One tab per account, reused across requests. Per-account serialisation is
  guaranteed by the account pool (``MUSE2API_ACCOUNT_MAX_CONCURRENCY=1``).
* A follow-up from the same user stays on that tab when the new ``messages``
  continue the conversation already on the page. Anything else opens a fresh
  thread, so two users never share a page.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import os
import re
import subprocess
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from ...accounts.media import MediaEvidence
from ...accounts.model import Account
from ...config import Settings
from ...core.image_checks import (
    account_limit,
    extract_muse_error,
    format_muse_error,
    is_quota_code,
    is_service_overloaded,
    limit_reset,
    may_exist,
    overloaded_failure,
    page_limit,
    quota_failure,
    quota_provider_code,
    says_nothing_made,
    text_failure,
)
from ...core.media import MAX_VIDEO_BYTES
from ...core.media_refs import MAX_IMAGE_BYTES
from ...core.models import MEDIA_V2
from ...core.prompt import followup_text
from ...errors import (
    AccountUnavailable,
    Muse2APIError,
    UpstreamAuthError,
    UpstreamError,
    UpstreamProxyError,
    UpstreamQuotaError,
    UpstreamRefused,
    UpstreamTimeout,
)
from ...net.proxy import ProxyRelay, TunnelError, check_tunnel, parse_proxy
from ...services.events import current_job_id
from ...services.tasks import note_media_phase
from ...upstream import muse
from ..base import (
    ChatRequest,
    DriverCapabilities,
    ImageRequest,
    InputImage,
    MediaResult,
    MuseDriver,
    ProgressCallback,
    SessionInfo,
    VideoRequest,
)
from . import dom, html_markdown, media_v2
from .cdp import CDPError, CDPSession
from .chromium import ChromiumProcess, find_chromium
from .html_markdown import html_to_markdown
from .verification import VerifiedTrials, registered_binding

log = logging.getLogger(__name__)

# Opt-in per-request tracing records lengths and counters, never raw prompts,
# signed links, attachment HTML or conversation identifiers.
_DEBUG_PROMPT = os.environ.get("MUSE2API_DEBUG_PROMPT", "") not in ("", "0")


def _prompt_debug(message: str) -> None:
    if _DEBUG_PROMPT:
        log.info("prompt-debug %s", message)


POLL_INTERVAL = 0.15
STABLE_POLLS_DONE = 4
STABLE_POLLS_FORCE = 40
# Past this many assistant bubbles the page gets slow and a new thread is cheaper.
HOT_BUBBLE_LIMIT = 16
MEDIA_UPLOAD_SEND_WAIT = 25.0
# A new thread often shows "Connecting..." for 10-30s and then answers normally.
STALL_GIVE_UP = 45.0
QUOTA_CACHE_SECONDS = 1800.0
# The send button can stay disabled while a video is still uploading.
VIDEO_SEND_WAIT = 180.0
_FILE_EXT = MappingProxyType({"image/jpeg": "jpg", "video/quicktime": "mov", "audio/mpeg": "mp3", "audio/mp4": "m4a"})


async def _finish_probe_cleanup(operation: Any) -> None:
    # A bare shield keeps running on cancellation but releases the slot
    # early. Join cleanup before the scheduler may admit another probe.
    cleanup = asyncio.ensure_future(operation)
    try:
        await asyncio.shield(cleanup)
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await cleanup
        raise


def quota_cache_seconds() -> float:
    """``MUSE2API_QUOTA_CACHE_S`` (read here: config.py has no knob for it)."""
    try:
        return max(0.0, float(os.environ.get("MUSE2API_QUOTA_CACHE_S", QUOTA_CACHE_SECONDS)))
    except ValueError:
        return QUOTA_CACHE_SECONDS


class AccountBusy(Muse2APIError):
    """Every tab of the account is serving a request; a quota read never takes one over."""

    status_code = 409
    error_type = "server_error"
    code = "account_busy"


class ProfileRequired(AccountUnavailable):
    """Only for a positively identified form *before* sending anything."""

    code = "profile_required"

    def __init__(self) -> None:
        super().__init__(category="profile_required")
        self.message = "Cần hoàn tất hồ sơ Muse trên trình duyệt. Chưa gửi yêu cầu."
        self.args = (self.message,)


def is_thread_url(url: str) -> bool:
    """A real muse conversation, not the empty "new thread" page."""
    path = urlsplit(url).path.rstrip("/")
    return path.startswith("/thread/") and path != "/thread/new"


def _common_prefix(a: str, b: str) -> str:
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return a[:i]


class SnapshotDeltas:
    """Turn cumulative page snapshots into append-only stream deltas.

    The page's reply text is not prefix-stable while it grows (a closing
    code fence or ``**`` marker moves as lines are added), so a delta taken
    straight from one snapshot can contradict the next. Only the prefix two
    consecutive snapshots agree on is stable enough to send, and only when
    it extends what the client already received (``sent``): a delta is
    never emitted that is not an extension of ``sent``, so joining the
    deltas can never duplicate or garble text. ``finish`` flushes the
    remainder once the reply is final, or returns ``None`` when the final
    text diverges from ``sent`` (the difference cannot be retracted).
    """

    def __init__(self) -> None:
        self.sent = ""
        self._previous = ""

    def feed(self, current: str) -> str:
        stable = _common_prefix(self._previous, current)
        self._previous = current
        if len(stable) > len(self.sent) and stable.startswith(self.sent):
            delta = stable[len(self.sent):]
            self.sent = stable
            return delta
        return ""

    def finish(self, final: str) -> str | None:
        if final.startswith(self.sent):
            delta = final[len(self.sent):]
            self.sent = final
            return delta
        return None


@dataclass
class Tab:
    account_id: str
    context_id: str
    target_id: str
    session: CDPSession
    hint: str | None = None
    turns: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    image_count: int = 0
    thread_url: str = ""
    quota_note: str = ""
    """Last ignored quota-hint snippet, so a page polled every 0.6s logs it once."""
    warm: bool = False
    """The page shows a started thread holding only the warm-up exchange."""
    busy: bool = False
    stale: bool = False
    """Cookies were renewed; close this tab once it is idle."""
    closed: bool = False
    last_used: float = field(default_factory=time.monotonic)

    @property
    def has_state(self) -> bool:
        return bool(self.turns or self.thread_url)


_Tab = Tab

_DRIVER_PATH = Path(__file__).resolve()
_HTML_MARKDOWN_PATH = Path(html_markdown.__file__).resolve()


def _git_commit() -> str:
    """Short commit of the checkout this code runs from; 'unknown' otherwise."""
    for parent in Path(__file__).resolve().parents:
        if not (parent / ".git").exists():
            continue
        try:
            done = subprocess.run(
                ["git", "-C", str(parent), "rev-parse", "--short", "HEAD"],
                capture_output=True, text=True, timeout=5, check=False)
            if done.returncode == 0 and done.stdout.strip():
                return done.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        break
    return "unknown"


class BrowserDriver(MuseDriver):
    name = "browser"
    capabilities = DriverCapabilities(
        chat=True, chat_images=True, image=True, image_edit=True, video=True, renew_session=True,
        quota=True,
    )

    def __init__(self, settings: Settings, *, media_binding: media_v2.Binding | None = None) -> None:
        self.settings = settings
        self._media_binding = media_binding
        self.verified_trials = VerifiedTrials()
        if self.media_binding is not None:
            self.capabilities = replace(self.capabilities, image_v2=True, video_v2=True)
        self._chromium: ChromiumProcess | None = None
        self._browser: CDPSession | None = None
        # One browser context (cookie jar) per account, holding up to
        # account_max_concurrency tabs; each request checks one tab out.
        self._contexts: dict[str, str] = {}
        # context id -> (proxy URL it was created with, its relay)
        self._routes: dict[str, tuple[str, ProxyRelay | None]] = {}
        self._tabs: dict[str, list[Tab]] = {}
        self._opening: dict[str, int] = {}
        self._tab_cond = asyncio.Condition()
        self._ctx_lock = asyncio.Lock()
        self._probe_contexts: set[str] = set()
        # Last quota snapshot per account (see ``quota``) and the lock serialising reads.
        self._quota_cache: dict[str, dict[str, Any]] = {}
        self._quota_locks: dict[str, asyncio.Lock] = {}
        self._warming: dict[str, asyncio.Task[None]] = {}
        self._reaper: asyncio.Task[None] | None = None

    @property
    def media_binding(self) -> media_v2.Binding | None:
        """Only reviewed concrete adapters can enable real browser dispatch."""
        if self.settings.driver == "mock":  # in-process offline injection, not a browser registry option
            return self._media_binding
        return registered_binding(self._media_binding)

    # ------------------------------------------------------------ lifecycle
    async def startup(self) -> None:
        # Build identity first: if a stale gateway is still running somewhere,
        # its log shows a different commit/paths than the code just deployed.
        log.info("browser driver build: commit=%s driver.py=%s html_markdown=%s",
                 _git_commit(), _DRIVER_PATH, _HTML_MARKDOWN_PATH)
        exe = find_chromium(self.settings.chromium_path)
        self._chromium = ChromiumProcess(
            exe, self.settings.cdp_port, self.settings.profile_dir,
            headless=self.settings.headless, proxy=self.settings.browser_proxy,
            data_dir=self.settings.data_dir,
        )
        ws_url = await self._chromium.start()
        self._browser = await CDPSession.connect(ws_url)
        await self._cleanup_orphan_targets(dispose_contexts=True)
        self._reaper = asyncio.create_task(self._reaper_loop())
        log.info("browser driver ready (tab_idle_timeout=%ss, max_open_tabs=%s)",
                 int(self.settings.tab_idle_timeout), self.settings.max_open_tabs)

    async def shutdown(self) -> None:
        if self._reaper:
            self._reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper
            self._reaper = None
        for task in self._warming.values():
            task.cancel()
        for tabs in self._tabs.values():
            for tab in tabs:
                await self._close_tab(tab)
        if self._browser:
            await self._browser.close()
        if self._chromium:
            await self._chromium.stop()
        await self._close_relays()

    async def health(self) -> dict[str, Any]:
        ok = self._browser is not None and not self._browser.closed
        tabs = [t for ts in self._tabs.values() for t in ts]
        return {"driver": self.name, "ok": ok, "tabs": len(tabs),
                "busy_tabs": sum(t.busy for t in tabs)}

    # ------------------------------------------------------------ tabs
    def _best_idle_tab(self, idle: list[Tab],
                       prefer: Callable[[Tab], bool] | None) -> Tab | None:
        """First idle tab matching ``prefer`` (any when ``prefer`` is None)."""
        return next((t for t in idle if prefer is None or prefer(t)), None)

    @staticmethod
    def _fallback_tab(idle: list[Tab]) -> Tab:
        """Idle tab without a conversation, else the first idle tab."""
        return next((t for t in idle if not t.has_state), idle[0])

    def _claim_or_plan(self, account: Account, tabs: list[Tab], limit: int,
                       prefer: Callable[[Tab], bool] | None) -> tuple[Tab | None, bool]:
        """Return (tab to use, or None; whether to open a fresh tab)."""
        idle = [t for t in tabs if not t.busy]
        idle.sort(key=lambda t: not t.warm)
        match = self._best_idle_tab(idle, prefer)
        can_open = len(tabs) + self._opening.get(account.id, 0) < limit
        if match is not None or (idle and not can_open):
            tab = match if match is not None else self._fallback_tab(idle)
            tab.busy = True
            tab.last_used = time.monotonic()
            return tab, False
        if can_open:
            self._opening[account.id] = self._opening.get(account.id, 0) + 1
            return None, True
        return None, False

    def _drop_dead_tabs(self, tabs: list[Tab]) -> list[Tab]:
        """Remove closed/stale tabs from ``tabs`` and return them for disposal."""
        dead: list[Tab] = []
        for t in [t for t in tabs
                  if t.closed or (not t.busy and (t.stale or t.session.closed))]:
            tabs.remove(t)
            dead.append(t)
        return dead

    async def _checkout(self, account: Account,
                        prefer: Callable[[Tab], bool] | None = None) -> Tab:
        """Reserve an idle tab of ``account``, opening a new one while under the
        per-account limit. An idle tab matching ``prefer`` wins; without one, a new
        tab beats reusing (and so wiping) a tab that holds another conversation.
        Pair every call with ``_checkin``."""
        await self._follow_route(account)
        limit = max(1, self.settings.account_max_concurrency)
        dead: list[Tab] = []
        tab: Tab | None = None
        async with self._tab_cond:
            while True:
                tabs = self._tabs.setdefault(account.id, [])
                dead.extend(self._drop_dead_tabs(tabs))
                tab, to_open = self._claim_or_plan(account, tabs, limit, prefer)
                if tab is not None or to_open:
                    break
                # The pool caps requests per account, so this only waits out a tab
                # that is still being closed.
                await self._tab_cond.wait()
        for t in dead:
            await self._close_tab(t)
        if tab:
            return tab
        await self._evict_idle_tabs_if_needed()
        try:
            tab = await self._open_tab(account)
        finally:
            async with self._tab_cond:
                self._opening[account.id] -= 1
                if tab:
                    tab.busy = True
                    tab.last_used = time.monotonic()
                    self._tabs.setdefault(account.id, []).append(tab)
                self._tab_cond.notify_all()
        if tab is None:
            message = f"failed to open a tab for account {account.id}"
            raise UpstreamError(message)
        log.info("opened tab %d for account %s", len(self._tabs[account.id]), account.id)
        return tab

    async def _checkin(self, tab: Tab) -> None:
        # Free the tab before taking the lock: a request cancelled while waiting for
        # the lock (client gone) must not leave its tab marked busy for good.
        tab.last_used = time.monotonic()
        tab.busy = False
        await asyncio.shield(self._notify_tabs())
        if tab.stale:
            await self._close_tab(tab)

    async def _cleanup_orphan_targets(self, *, dispose_contexts: bool = False) -> int:
        """Close orphaned muse.ai CDP page targets (and optionally unused contexts)
        left behind by prior gateway runs after re-attaching to Chromium."""
        if self._browser is None or self._browser.closed:
            return 0
        async with self._tab_cond:
            tracked = {t.target_id for ts in self._tabs.values() for t in ts}
            tracked_ctx = set(self._contexts.values()) | set(self._routes.keys()) | self._probe_contexts
        res: dict[str, Any] = {}
        with contextlib.suppress(CDPError, TimeoutError):
            res = await self._browser.send("Target.getTargets") or {}
        closed = 0
        for info in res.get("targetInfos", []):
            if not isinstance(info, dict) or info.get("type") != "page":
                continue
            tid = str(info.get("targetId") or "")
            url = str(info.get("url") or "")
            ctx_id = str(info.get("browserContextId") or "")
            if not tid or tid in tracked or ctx_id in self._probe_contexts:
                continue
            should_close = "muse.ai" in url or (
                dispose_contexts and bool(ctx_id) and ctx_id not in tracked_ctx
            )
            if should_close:
                with contextlib.suppress(CDPError, TimeoutError):
                    await self._browser.send("Target.closeTarget", {"targetId": tid})
                    closed += 1
        if dispose_contexts:
            ctxs: dict[str, Any] = {}
            with contextlib.suppress(CDPError, TimeoutError):
                ctxs = await self._browser.send("Target.getBrowserContexts") or {}
            for cid in ctxs.get("browserContextIds", []):
                if cid and cid not in tracked_ctx:
                    with contextlib.suppress(CDPError, TimeoutError):
                        await self._browser.send("Target.disposeBrowserContext", {"browserContextId": cid})
        if closed:
            log.info("closed %d orphaned browser tab(s) to free memory", closed)
        return closed

    async def _reaper_loop(self) -> None:
        """Periodically close idle tabs older than ``tab_idle_timeout`` to free RAM/CPU."""
        while True:
            await asyncio.sleep(min(30.0, max(5.0, self.settings.tab_idle_timeout or 30.0)))
            timeout = self.settings.tab_idle_timeout
            if timeout <= 0:
                continue
            cutoff = time.monotonic() - timeout
            to_close: list[Tab] = []
            async with self._tab_cond:
                for tabs in self._tabs.values():
                    for t in tabs:
                        if not t.busy and not t.closed and not t.warm and t.last_used <= cutoff:
                            t.busy = True  # reserve so no checkout grabs it while closing
                            to_close.append(t)
            for t in to_close:
                await self._close_tab(t)
            if to_close:
                log.info("closed %d idle browser tab(s) to free memory", len(to_close))
            await self._cleanup_orphan_targets(dispose_contexts=False)

    async def _evict_idle_tabs_if_needed(self) -> None:
        """Close the least-recently-used idle tab(s) when total open tabs hit ``max_open_tabs``."""
        cap = self.settings.max_open_tabs
        if cap <= 0:
            return
        to_close: list[Tab] = []
        async with self._tab_cond:
            all_open = [t for ts in self._tabs.values() for t in ts if not t.closed]
            excess = len(all_open) - (cap - 1)
            if excess > 0:
                idle = [t for t in all_open if not t.busy]
                # Prefer closing non-warm tabs first, oldest last_used first.
                idle.sort(key=lambda t: (t.warm, t.last_used))
                for t in idle[:excess]:
                    t.busy = True
                    to_close.append(t)
        for t in to_close:
            await self._close_tab(t)
        if to_close:
            log.info("evicted %d LRU idle tab(s) to stay within max_open_tabs=%d", len(to_close), cap)

    async def _notify_tabs(self) -> None:
        async with self._tab_cond:
            self._tab_cond.notify_all()

    async def _ensure_browser(self) -> CDPSession:
        if self._browser is not None and not self._browser.closed:
            return self._browser
        log.info("reconnecting browser / CDP session...")
        if self._chromium is None:
            message = "chromium process was never started"
            raise RuntimeError(message)
        ws_url = await self._chromium.start()
        self._browser = await CDPSession.connect(ws_url)
        self._contexts.clear()
        await self._close_relays()
        return self._browser

    async def _browser_send(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send a CDP command, reconnecting once on transport-level failure."""
        browser = await self._ensure_browser()
        try:
            return await browser.send(method, params)
        except Exception:  # noqa: BLE001 - reconnect and retry once on transport errors
            browser = await self._ensure_browser()
            return await browser.send(method, params)

    async def _context(self, account: Account) -> str:
        async with self._ctx_lock:
            await self._ensure_browser()
            if ctx := self._contexts.get(account.id):
                return ctx
            proxy = self.resolve_proxy(account)
            params: dict[str, Any] = {"disposeOnDetach": False}
            relay: ProxyRelay | None = None
            if proxy:
                relay = ProxyRelay(parse_proxy(proxy))
                params["proxyServer"] = await relay.start()
            try:
                res = await self._browser_send("Target.createBrowserContext", params)
            except BaseException:
                if relay:
                    await relay.close()
                raise
            context_id = res["browserContextId"]
            self._contexts[account.id] = context_id
            self._routes[context_id] = (proxy, relay)
            return context_id

    # ------------------------------------------------------------ proxies
    async def _check_proxy(self, proxy: str) -> None:
        """Raise :class:`UpstreamProxyError` unless the proxy can reach muse.ai.
        Without this a dead proxy only shows up as a page that never loads."""
        try:
            await check_tunnel(parse_proxy(proxy), urlsplit(muse.SITE).hostname or "")
        except TunnelError as exc:
            message = f"the account's proxy failed: {exc}"
            raise UpstreamProxyError(message) from None

    async def _blame_proxy(self, tab: Tab) -> None:
        """Called when a page did not load: raises if the tab's proxy is the cause."""
        proxy = self._routes.get(tab.context_id, ("", None))[0]
        if proxy:
            await self._check_proxy(proxy)

    async def _follow_route(self, account: Account) -> None:
        """Leave a context whose proxy is no longer the account's."""
        try:
            proxy = self.resolve_proxy(account)
        except UpstreamProxyError:
            await self.proxy_changed(account)
            raise
        context_id = self._contexts.get(account.id)
        if context_id and self._routes.get(context_id, ("", None))[0] != proxy:
            await self.proxy_changed(account)

    async def proxy_changed(self, account: Account) -> None:
        """Retire the account's context: idle tabs close now, a tab serving a request
        finishes it and closes at check-in, and new tabs get a new context."""
        warming = self._warming.get(account.id)
        if warming and warming is not asyncio.current_task():
            warming.cancel()
        async with self._ctx_lock:
            context_id = self._contexts.pop(account.id, None)
        async with self._tab_cond:
            idle = self._retire_tabs(account)
        for tab in idle:
            await self._close_tab(tab)
        async with self._tab_cond:
            used = any(t.context_id == context_id for t in self._tabs.get(account.id, []))
        if context_id and not used:
            await self._dispose_context(context_id)

    async def _dispose_context(self, context_id: str) -> None:
        _, relay = self._routes.pop(context_id, ("", None))
        if self._browser and not self._browser.closed:
            with contextlib.suppress(Exception):
                await self._browser.send(
                    "Target.disposeBrowserContext", {"browserContextId": context_id},
                )
        if relay:
            await relay.close()

    async def _close_relays(self) -> None:
        routes, self._routes = self._routes, {}
        for _, relay in routes.values():
            if relay:
                await relay.close()

    async def _open_tab(self, account: Account, *, context_id: str | None = None) -> Tab:
        if missing := muse.missing_session_cookies(account.cookies):
            message = f"account is missing session cookies: {', '.join(missing)}"
            raise UpstreamAuthError(message)
        await self._ensure_browser()
        if self._chromium is None:
            message = "chromium process was never started"
            raise RuntimeError(message)
        if context_id is None:
            if account.id not in self._contexts and (proxy := self.resolve_proxy(account)):
                await self._check_proxy(proxy)
            context_id = await self._context(account)
        # A window per tab: Chromium throttles background tabs of a shared window,
        # which made parallel requests on one account run one after another.
        # A lost response is not proof that creation failed. Do not open
        # another temporary target; the isolated context owns partial opens.
        create = ((await self._ensure_browser()).send
                  if context_id in getattr(self, "_probe_contexts", ()) else self._browser_send)
        target = await create(
            "Target.createTarget",
            {"url": "about:blank", "browserContextId": context_id, "newWindow": True},
        )
        target_id = target["targetId"]
        session = None
        try:
            session = await CDPSession.connect(
                f"ws://127.0.0.1:{self._chromium.port}/devtools/page/{target_id}",
            )
            for domain in ("Page", "Runtime", "Network"):
                await session.send(f"{domain}.enable")
            await session.send("Emulation.setFocusEmulationEnabled", {"enabled": True})
            await session.send("Page.setWebLifecycleState", {"state": "active"})
            await self._set_cookies(session, account)
        except BaseException:
            await _finish_probe_cleanup(self._close_probe_target(target_id,session))
            raise
        tab = Tab(account.id, context_id, target_id, session)
        # The proxy changed while this tab was opening: serve one request, then close.
        tab.stale = self._contexts.get(account.id) != context_id
        return tab

    async def _close_probe_target(self, target_id: str, session: CDPSession | None) -> None:
        # The probe uses the same account context but does not own it.
        if session is not None:
            with contextlib.suppress(Exception):
                await session.close()
        if self._browser and not self._browser.closed:
            with contextlib.suppress(Exception):
                await self._browser.send("Target.closeTarget", {"targetId":target_id})

    async def _close_tab(self, tab: Tab) -> None:
        """Idempotent; marks the tab closed first so a cancelled close never leaves it
        counted as open or busy."""
        if tab.closed:
            return
        tab.closed, tab.busy = True, False
        await asyncio.shield(self._dispose_tab(tab))

    async def _dispose_tab(self, tab: Tab) -> None:
        async with self._tab_cond:
            tabs = self._tabs.get(tab.account_id, [])
            if tab in tabs:
                tabs.remove(tab)
            context_id: str | None = None
            if self._contexts.get(tab.account_id) == tab.context_id:
                if not tabs and not self._opening.get(tab.account_id):
                    context_id = self._contexts.pop(tab.account_id, None)
            elif not any(t.context_id == tab.context_id for t in tabs):
                context_id = tab.context_id  # retired by a proxy change
            self._tab_cond.notify_all()
        await tab.session.close()
        if self._browser and not self._browser.closed:
            with contextlib.suppress(Exception):
                await self._browser.send("Target.closeTarget", {"targetId": tab.target_id})
        if context_id:
            await self._dispose_context(context_id)

    @staticmethod
    async def _set_cookies(session: CDPSession, account: Account) -> None:
        floor = time.time() + 3600
        for name, value in account.cookies.items():
            if not value:
                continue
            exp = account.cookie_expires.get(name) or 0
            params = {
                "name": name,
                "value": value,
                "domain": ".muse.ai",
                "path": "/",
                "secure": True,
                # Never hand Chromium a past expiry; it would drop the cookie silently.
                "expires": exp if exp > floor else time.time() + 7 * 86400,
            }
            if name.startswith("__Host-"):
                # Chromium rejects __Host- cookies that carry a Domain attribute.
                params.pop("domain")
                params["url"] = "https://muse.ai/"
            await session.send("Network.setCookie", params)

    @staticmethod
    def _forget(tab: Tab) -> None:
        tab.warm = False
        tab.hint = None
        tab.turns = []
        tab.image_count = 0
        tab.thread_url = ""

    @staticmethod
    def _turn_pair_text(pair: Any) -> tuple[str, str] | None:
        """Render a (role, text) pair as strings when it really is a 2-item sequence."""
        try:
            first, second = pair
        except (TypeError, ValueError):
            return None
        return str(first), str(second)

    @staticmethod
    def _restore_turns(hot: dict[str, Any]) -> list[tuple[str, str]]:
        """Rebuild the saved turn list from a hot-page record."""
        turns: list[tuple[str, str]] = []
        for item in cast(list[Any], hot.get("turns") or []):
            if isinstance(item, (list, tuple)):
                converted = BrowserDriver._turn_pair_text(item)
                if converted is not None:
                    turns.append(converted)
        return turns

    @staticmethod
    def _parse_image_count(hot: dict[str, Any]) -> int:
        try:
            return int(hot.get("image_count") or 0)
        except (TypeError, ValueError):
            return 0

    def _load_hot(self, tab: Tab, account: Account) -> None:
        """Restore the last conversation after a restart or a new browser tab."""
        if tab.turns or tab.thread_url:
            return
        hot = account.meta.get("hot_page")
        if not isinstance(hot, dict):
            return
        hot_dict = cast(dict[str, Any], hot)
        tab.turns = self._restore_turns(hot_dict)
        tab.hint = hot_dict.get("hint") or None
        tab.thread_url = str(hot_dict.get("url") or "")
        tab.image_count = self._parse_image_count(hot_dict)

    def _save_hot(self, tab: Tab, account: Account, req: ChatRequest, url: str) -> None:
        if url:
            tab.thread_url = url
        tab.hint = req.conversation_hint
        tab.turns = req.turns
        tab.image_count = len(req.images)
        account.meta["hot_page"] = {
            "hint": req.conversation_hint or "",
            "turns": [list(turn) for turn in req.turns],
            "url": tab.thread_url,
            "image_count": tab.image_count,
        }

    async def _href(self, tab: Tab) -> str:
        try:
            return (await tab.session.evaluate("location.href")) or ""
        except CDPError:
            return ""

    def _same_thread(self, href: str, tab: Tab) -> bool:
        """``href`` is a real conversation page, matching the tab's saved thread."""
        if not is_thread_url(href):
            return False
        if not tab.thread_url:
            return True
        return urlsplit(href).path.rstrip("/") == urlsplit(tab.thread_url).path.rstrip("/")

    def _chat_blocked(self, state: dict[str, Any]) -> bool:
        """True when the page cannot take another message right now."""
        if state.get("generating"):
            return True
        if any(hint in state.get("tail", "") for hint in dom.STALL_HINTS):
            return True
        return (state.get("agentCount") or 0) >= HOT_BUBBLE_LIMIT

    async def _on_thread(self, tab: Tab) -> bool:
        """The open page is the saved conversation and can take another message."""
        href = await self._href(tab)
        if not self._same_thread(href, tab):
            return False
        try:
            page: dict[str, Any] = await tab.session.evaluate(dom.PAGE_STATE) or {}
            state = await self._state(tab)
        except CDPError:
            return False
        if not page.get("hasInput") or page.get("connecting") or page.get("profileRequired"):
            return False
        return not self._chat_blocked(state)

    _SOFT_NAV_TIMEOUT = 8.0

    async def _soft_new_thread(self, tab: Tab) -> bool:
        """Switch an already loaded muse.ai page to a blank thread without reloading it.
        False means the caller should fall back to a full navigation."""
        with contextlib.suppress(CDPError, TimeoutError):
            if not await tab.session.evaluate(dom.SOFT_NEW_THREAD, timeout=5.0):
                return False
            deadline = time.monotonic() + self._SOFT_NAV_TIMEOUT
            while time.monotonic() < deadline:
                await asyncio.sleep(0.25)
                if await tab.session.evaluate(dom.FRESH_THREAD, timeout=5.0):
                    return True
        return False

    @staticmethod
    def _note_readiness_failure(state: dict[str, Any], cause: str, probe_failures: int = 0) -> None:
        """Log only fixed classes and booleans; never put DOM text or URL in evidence."""
        path = state.get("path")
        document = state.get("readyState")
        hydration = state.get("hydration")
        evidence = {
            "cause": cause, "probeFailures": probe_failures,
            "pathClass": ("new_thread" if path == "/thread/new" else "existing_thread"
                          if isinstance(path, str) and path.startswith("/thread/") else "other" if path else "unobserved"),
            "document": document if document in ("loading", "interactive", "complete") else "unobserved",
            "hydration": hydration if hydration in ("absent", "hydrated", "pending") else "unobserved",
            **{field: state.get(field) if type(state.get(field)) is bool else None
               for field in ("hasInput", "inputEnabled", "connecting", "ready")},
        }
        note_media_phase(readiness=evidence)
        correlation = current_job_id.get()
        log.warning("browser readiness before submission job=%s evidence=%s", correlation or "untracked", evidence)

    def readiness_scope(self, account: Account) -> str:
        import hashlib

        from ...accounts.readiness import account_scope
        try:
            route=self.resolve_proxy(account)
        except UpstreamProxyError:
            route="unavailable"
        return hashlib.sha256((account_scope(account)+"\0"+route).encode()).hexdigest()

    @contextlib.asynccontextmanager
    async def _isolated_probe_context(self, account: Account):
        proxy=self.resolve_proxy(account)
        relay=ProxyRelay(parse_proxy(proxy)) if proxy else None
        context_id=None
        try:
            params: dict[str, Any]={"disposeOnDetach":True}
            if relay:
                params["proxyServer"]=await relay.start()
            # Do not retry creation: an ambiguous CDP response could leave a duplicate context.
            browser=await self._ensure_browser()
            context_id=(await browser.send("Target.createBrowserContext",params))["browserContextId"]
            self._probe_contexts.add(context_id)
            yield context_id
        finally:
            try:
                if context_id:
                    await _finish_probe_cleanup(self._dispose_context(context_id))
            finally:
                self._probe_contexts.discard(context_id)
                if relay:
                    await _finish_probe_cleanup(relay.close())

    async def probe_readiness(self, account: Account) -> tuple[str, str | None, dict[str, Any]]:
        """Only navigate/read the privately owned temporary target; never send."""
        from .readiness_probe import poll_page

        started = time.monotonic()
        try:
            async with self._isolated_probe_context(account) as context_id:
                tab = await self._open_tab(account, context_id=context_id)
                try:
                    await tab.session.send("Page.navigate", {"url": muse.NEW_THREAD_URL})
                    state, reason, diagnostics = await poll_page(tab.session)
                    if state == "eligible":
                        try:
                            diagnostics["_media"] = await asyncio.wait_for(
                                media_v2.observe(tab, getattr(self, "media_binding", None),
                                                 trials=getattr(self, "verified_trials", None),
                                                 scope=self.readiness_scope(account)), 3.0,
                            )
                        except Exception:
                            # Optional controls are not authentication evidence.
                            diagnostics["_media"] = MediaEvidence(temporary_error=True)
                    return state, reason, diagnostics
                finally:
                    # The target belongs to this isolated context, not to the
                    # customer tab pool. Finish close *before* disposing it.
                    await _finish_probe_cleanup(self._close_probe_target(tab.target_id, tab.session))
        except UpstreamAuthError:
            if muse.missing_session_cookies(account.cookies):
                state, reason, cause = "signed_out", "account", "missing_session"
            else:
                state, reason, cause = "unknown", "unknown", "probe_error"
        except (TimeoutError, ConnectionError, OSError, UpstreamProxyError):
            state, reason, cause = "unknown", "network", "network"
        except Exception:
            state, reason, cause = "unknown", "unknown", "probe_error"
        return state, reason, {
            "wait_ms": min(45000, max(0, round((time.monotonic() - started) * 1000))),
            "sample_count": 0, "transient_reads": 0, "final_reason": cause,
            "unmet": ["read_failed"],
        }

    async def _new_thread(self, tab: Tab) -> None:
        self._forget(tab)
        if await self._soft_new_thread(tab):
            return
        try:
            await tab.session.send("Page.navigate", {"url": muse.NEW_THREAD_URL})
        except TimeoutError:
            self._note_readiness_failure({}, "navigation_timeout")
            await self._blame_proxy(tab)
            message = "muse.ai navigation timed out"
            raise UpstreamTimeout(message) from None
        deadline = time.monotonic() + self.settings.page_ready_timeout
        state: dict[str, Any] = {}
        probe_failures = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(0.25)
            # A busy page can leave Runtime.evaluate unanswered while it loads; poll again.
            try:
                state = await tab.session.evaluate(dom.PAGE_STATE, timeout=5.0) or {}
                # Ready is not enough: the app may have redirected the
                # navigation back to the previous thread, whose composer would
                # silently take this request's prompt.
                if state.get("profileRequired") is True:
                    tab.stale = True
                    raise ProfileRequired()
                if state.get("ready") and state.get("path") == "/thread/new":
                    return
            except (CDPError, TimeoutError):
                probe_failures += 1
        login = state.get("loginRequired") is True and not state.get("connecting")
        self._note_readiness_failure(state, "login_hint" if login else "page_not_ready", probe_failures)
        await self._blame_proxy(tab)
        if login:
            message = "muse.ai redirected to login; cookies are no longer valid"
            raise UpstreamAuthError(message)
        message = "muse.ai page did not become ready"
        raise UpstreamTimeout(message)

    # ------------------------------------------------------------ input
    async def _attach(self, tab: Tab, images: list[InputImage]) -> None:
        for idx, img in enumerate(images):
            ext = _FILE_EXT.get(img.mime, img.mime.split("/")[-1])
            script = dom.attach_file(
                base64.b64encode(img.data).decode(), img.mime, f"input_{idx}.{ext}")
            if img.mime.startswith("video/"):
                res: dict[str, Any] | None = await tab.session.evaluate(script, timeout=120.0)
            else:
                res = await tab.session.evaluate(script)
            if (res or {}).get("err") == "profile-required":
                tab.stale = True
                raise ProfileRequired()
            if not (res or {}).get("ok"):
                message = "failed to attach file"
                raise UpstreamError(message)
        if images:
            await asyncio.sleep(1.0)

    async def _attach_checked(self, tab: Tab, files: list[InputImage]) -> None:
        """Observe each addition before sending another change event on the same input."""
        deadline = time.monotonic() + 120
        try:
            initial = await tab.session.evaluate(dom.COMPOSER_FILES)
            if not initial or initial.get("count") != 0:
                raise UpstreamRefused("Không xác nhận được ô nhập trống.", code="attachment_unverified")
            for index, item in enumerate(files, 1):
                ext = _FILE_EXT.get(item.mime, item.mime.split("/")[-1])
                script = dom.attach_file(base64.b64encode(item.data).decode(), item.mime, f"input_{index}.{ext}")
                result = await tab.session.evaluate(script, timeout=120)
                del script
                if (result or {}).get("err") == "profile-required":
                    raise ProfileRequired()
                if not (result or {}).get("ok"):
                    raise UpstreamRefused(f"Không đính kèm được tệp {index}.", code="attachment_unverified")
                until = min(deadline, time.monotonic() + 20)
                while True:
                    state = await tab.session.evaluate(dom.COMPOSER_FILES)
                    if state and not state.get("error") and state.get("count") == index and not state.get("busy"):
                        break
                    if time.monotonic() >= until or (state and state.get("error")):
                        raise UpstreamRefused(
                            f"Muse chưa hiển thị đủ tệp ở vị trí {index}/{len(files)}. Chưa gửi lệnh.",
                            code="attachment_unverified")
                    await asyncio.sleep(0.3)
        except BaseException:
            tab.stale = True
            raise

    async def _send(self, tab: Tab, prompt: str, *, wait: float = 5.0, media_upload: bool = False,
                    expected_files: int = 0) -> None:
        res: dict[str, Any] | None = await tab.session.evaluate(dom.fill_input(prompt))
        if (res or {}).get("err") == "profile-required":
            tab.stale = True
            raise ProfileRequired()
        if not (res or {}).get("ok"):
            message = "cannot fill chat input"
            raise UpstreamError(message)
        assert res is not None
        _prompt_debug(f"fill page_len={res.get('len')} expected_len={res.get('expectedLen')}")
        if res.get("matches") is not True:
            log.warning("Prompt mismatch before send (expected=%s, actual=%s)",
                        res.get("expectedLen"), res.get("len"))
            raise UpstreamRefused("Nội dung trong ô nhập khác với yêu cầu. Đã dừng trước khi gửi.",
                                  code="prompt_mismatch")
        deadline = time.monotonic() + wait
        send_state = None
        while time.monotonic() < deadline:
            send_state = await tab.session.evaluate(dom.guarded_send(expected_files) if expected_files else dom.CLICK_SEND)
            if expected_files and send_state == "missing-files":
                tab.stale = True
                raise UpstreamRefused("Tệp tham chiếu bị thiếu trước khi gửi.", code="attachment_unverified")
            if send_state == "wrong-origin":
                tab.stale = True
                raise UpstreamRefused("Muse page changed before send.", code="page_changed")
            if send_state == "profile-required":
                tab.stale = True
                raise ProfileRequired()
            if send_state == "clicked":
                return
            await asyncio.sleep(0.1)
        if expected_files or (send_state == "disabled" and media_upload):
            tab.stale = True
            raise UpstreamTimeout("Nút gửi chưa sẵn sàng. Chưa gửi yêu cầu tới Muse AI.",
                                code="media_preflight_connection")
        for kind in ("keyDown", "keyUp"):
            await tab.session.send(
                "Input.dispatchKeyEvent",
                {"type": kind, "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13,
                 **({"text": "\r"} if kind == "keyDown" else {})},
            )
        await asyncio.sleep(0.5)
        if not await tab.session.evaluate(dom.INPUT_EMPTY):
            message = "send button not found and Enter did not submit"
            raise UpstreamError(message)

    def _quota_hint_snippet(self, tail: str) -> tuple[str, str] | None:
        """(hit, snippet) when the page tail carries a quota hint."""
        low = tail.lower()
        hit = next((h for h in dom.QUOTA_HINTS if h in low), None)
        if hit is None:
            return None
        i = low.find(hit)
        snippet = " ".join(tail[max(0, i - 120):i + 120].split())
        return hit, snippet

    async def _state(self, tab: Tab) -> dict[str, Any]:
        state: dict[str, Any] = await tab.session.evaluate(dom.CHAT_STATE) or {}
        # The bubble's innerText is the *rendered* text: markdown markers are
        # lost and zero-width renderer artifacts leak in. Convert the bubble's
        # HTML back to markdown so lastText is the reply's source form. The
        # rendered text stays as the fallback if conversion ever fails.
        if state.get("lastHtml"):
            try:
                state["lastText"] = html_to_markdown(state["lastHtml"]) \
                    or state.get("lastText", "")
            except Exception:  # noqa: BLE001 - polling must not die on one bad page
                log.warning("bubble HTML to markdown failed; using rendered text",
                            exc_info=True)
        tail = state.get("tail", "")
        hint = self._quota_hint_snippet(tail)
        if hint is None:
            return state
        hit, snippet = hint
        # The page tail also holds the prompt and the thread-history sidebar, and
        # matching it cooled down accounts whose images muse.ai went on to deliver.
        # Only a finished agent reply that says so counts; anything else is logged.
        # And it has to say that this account ran out: an answer can be about limits.
        reply = state.get("lastText", "")
        if not state.get("generating") and hit in reply.lower() and account_limit(reply):
            log.warning("quota hint %r in completed reply", hit)
            message = f"muse.ai reports the account is out of quota: {hit}"
            error = UpstreamQuotaError(message, cooldown_until=limit_reset(reply),
                                       provider_code=quota_provider_code(reply), muse_message=reply)
            error.page_state = state  # type: ignore[attr-defined]  # for _media_state
            raise error
        if snippet != tab.quota_note:
            tab.quota_note = snippet
            log.info("ignoring quota hint %r outside the reply", hit)
        return state

    async def _media_state(self, tab: Tab) -> dict[str, Any]:
        """The page while waiting for media. A reply about the limit is left to ``text_failure``:
        it knows whether the reply is new and whether it still promises the file."""
        try:
            return await self._state(tab)
        except UpstreamQuotaError as exc:
            state: dict[str, Any] | None = getattr(exc, "page_state", None)
            if state is None:
                raise
            return state

    async def _prepare(self, tab: Tab, prompt: str, images: list[InputImage]) -> dict[str, Any]:
        try:
            await self._new_thread(tab)
            base = await self._state(tab)
            checked = len(images) > 1 or any(not img.mime.startswith("image/") for img in images)
            if checked:
                await self._attach_checked(tab, images)
            else:
                await self._attach(tab, images)
            # A new thread can render before its connection and uploads are ready.
            deadline = time.monotonic() + 15
            while True:
                state = await self._state(tab)
                if not self._chat_blocked(state):
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("media workspace not ready")
                await asyncio.sleep(0.5)
        except (CDPError, ConnectionError, TimeoutError, UpstreamTimeout) as exc:
            tab.stale = True
            raise UpstreamTimeout("Mất kết nối khi chuẩn bị yêu cầu, chưa gửi tới Muse AI.",
                                code="media_preflight_connection") from exc
        # This is the next attempted browser send, not proof of provider acceptance.
        # The file digests are from the exact bytes passed to attach_file above.
        inputs = [{"order": index, "mime": img.mime, "sha256": hashlib.sha256(img.data).hexdigest()}
                  for index, img in enumerate(images, 1)]
        fingerprint = hashlib.sha256()
        for ref in inputs:
            fingerprint.update(f"{ref['order']}:{ref['mime']}:{ref['sha256']}\\n".encode())
        note_media_phase(phase="dispatching", dispatchAt=time.time_ns() // 1_000_000,
                         dispatchPrompt=prompt, inputDigests=inputs, inputDigest=fingerprint.hexdigest(),
                         correlation="unmatchable", correlationReason="no_verified_provider_reference")
        try:
            if checked:
                await self._send(tab, prompt, wait=MEDIA_UPLOAD_SEND_WAIT, media_upload=True,
                                 expected_files=len(images))
            elif images:
                await self._send(tab, prompt, wait=MEDIA_UPLOAD_SEND_WAIT, media_upload=True)
            else:
                await self._send(tab, prompt)
        except (UpstreamAuthError, UpstreamProxyError, UpstreamQuotaError) as exc:
            tab.stale = True
            failure = UpstreamTimeout("Media submission requires reconciliation.",
                                      code="media_submission_unknown")
            failure.retryable = False
            raise failure from exc
        return base

    async def _deny_approvals(self, tab: Tab) -> None:
        denied: list[Any] = await tab.session.evaluate(dom.DENY_APPROVALS) or []
        if denied:
            log.info("denied %d muse.ai approval request(s)", len(denied))

    # ------------------------------------------------------------ chat
    async def _live_continuation(self, tab: Tab) -> bool:
        """This tab already shows the stored conversation, even if its URL is still /thread/new."""
        last_user = next((text for role, text in reversed(tab.turns) if role == "user"), "")
        if not last_user:
            return False
        try:
            page: dict[str, Any] = await tab.session.evaluate(dom.PAGE_STATE) or {}
            if not page.get("hasInput"):
                return False
            state = await self._state(tab)
            present = await tab.session.evaluate(
                f"!!(document.body && document.body.innerText.includes({dom.q(last_user[:80])}))",
            )
        except CDPError:
            return False
        return bool(present) and not self._chat_blocked(state)

    async def _open_saved(self, tab: Tab) -> None:
        tab.warm = False
        await tab.session.send("Page.navigate", {"url": tab.thread_url})
        deadline = time.monotonic() + self.settings.page_ready_timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(0.25)
            if await self._on_thread(tab):
                return
        await self._blame_proxy(tab)
        message = "saved conversation did not become ready"
        raise UpstreamTimeout(message)

    async def _pick_chat_tab(self, account: Account, req: ChatRequest) -> Tab:
        """Select a tab for the request: named conversations reuse their tab."""
        hint = req.conversation_hint or ""
        if hint:
            # A named conversation reuses the tab already holding it; a new one takes
            # a warm thread rather than opening a cold tab.
            def owned(t: Tab) -> bool:
                return t.has_state and (t.hint or "") == hint

            has_own = any(owned(t) for t in self._tabs.get(account.id, []))
            return await self._checkout(
                account, prefer=owned if has_own else (lambda t: owned(t) or t.warm))
        # No identity (no `user` field): never latch onto a tab another
        # anonymous request was using, or two clients without `user`
        # would share one thread. Prefer a fresh/stateless tab instead.
        return await self._checkout(account, prefer=lambda t: not t.has_state)

    async def _open_fresh_thread(self, tab: Tab, account: Account, hint: str) -> bool:
        """Drop any stale hot-page hint and start a thread on ``tab``.

        True when a new thread was navigated to (not a warm one)."""
        saved = account.meta.get("hot_page")
        if isinstance(saved, dict) and (cast(dict[str, Any], saved).get("hint") or "") == hint:
            account.meta.pop("hot_page", None)
        if tab.warm:
            log.info("using a warm thread")
            _prompt_debug("thread=warm (started thread, warm-up history only)")
            self._forget(tab)
            return False
        log.info("opening a new thread")
        _prompt_debug("thread=new")
        await self._new_thread(tab)
        return True

    async def _continue_existing_thread(self, tab: Tab, follow: str,
                                        images: list[InputImage]) -> tuple[str, list[InputImage]] | None:
        """Continue the tab's thread when usable; else return None to open fresh."""
        _prompt_debug("thread=reused (follow-up on the saved conversation)")
        if await self._on_thread(tab) or await self._live_continuation(tab):
            log.info("reusing hot page")
            return follow, images[tab.image_count:]
        if tab.thread_url:
            log.info("reopening saved conversation")
            await self._open_saved(tab)
            return follow, images[tab.image_count:]
        return None

    async def _try_continue(self, tab: Tab, req: ChatRequest, hint: str,
                            ) -> tuple[str, list[InputImage]] | None:
        """Attempt to continue the saved conversation; None when a fresh thread is needed."""
        same_owner = bool(hint) and (tab.hint or "") == hint
        if not (tab.turns and same_owner):
            return None
        follow = followup_text(tab.turns, req.turns)
        if not (follow and len(req.images) >= tab.image_count):
            return None
        if not (tab.thread_url or await self._live_continuation(tab)):
            return None
        return await self._continue_existing_thread(tab, follow, req.images)

    async def _resolve_thread(self, tab: Tab, account: Account, req: ChatRequest,
                              hint: str) -> tuple[str, list[InputImage], bool]:
        """Decide whether to continue the tab's thread or open a fresh one.

        The flag is True when a new thread was navigated to."""
        # The saved conversation (restored after a restart) may only go into a
        # tab while no other tab of the account already holds a conversation.
        if hint and not any(t.has_state for t in self._tabs.get(account.id, []) if t is not tab):
            self._load_hot(tab, account)
        continued = await self._try_continue(tab, req, hint)
        if continued is not None:
            return (*continued, False)
        # Anonymous requests never continue a thread, even if the tab happens to
        # hold one: without an identity there is no way to know it is the same
        # client, so open a new thread and send the full prompt instead.
        fresh = await self._open_fresh_thread(tab, account, hint)
        return req.prompt, req.images, fresh

    async def _begin_chat(self, account: Account, req: ChatRequest):
        """Send ``req`` on the saved conversation when it continues that page."""
        hint = req.conversation_hint or ""
        tab = await self._pick_chat_tab(account, req)
        previous_url = ""
        with contextlib.suppress(Exception):  # the URL only feeds a guard
            previous_url = await self._href(tab)
        _prompt_debug(f"begin hint_present={bool(hint)} "
                      f"tab_warm={tab.warm} tab_turns={len(tab.turns)}")
        attempted_send = False
        try:
            prompt, images, fresh = await self._resolve_thread(tab, account, req, hint)
            base = await self._state(tab)
            if fresh and base.get("agentCount"):
                # The navigation claimed a fresh thread but the page still
                # shows the previous conversation: sending here would post
                # into that thread, and polling could read its bubbles.
                log.warning("new thread still shows %s agent bubbles; "
                            "navigating again", base.get("agentCount"))
                await self._new_thread(tab)
                base = await self._state(tab)
                if base.get("agentCount"):
                    message = ("could not open a fresh thread: the page still "
                               "shows the previous conversation")
                    raise UpstreamError(message)
            if fresh:
                base["previousUrl"] = previous_url
            _prompt_debug(f"base agent_count={base.get('agentCount')} "
                          f"base_last_len={len(base.get('lastText', ''))} "
                          f"prompt_len={len(prompt)}")
            await self._attach(tab, images)
            attempted_send = True
            if any(i.mime.startswith("video/") for i in images):
                await self._send(tab, prompt, wait=VIDEO_SEND_WAIT)
            else:
                await self._send(tab, prompt)
        except CDPError as exc:
            await self._close_tab(tab)
            await self._checkin(tab)
            message = "browser error while preparing conversation"
            failure = UpstreamError(message)
            if attempted_send:
                failure.retryable = False
            raise failure from exc
        except BaseException as exc:
            if attempted_send and isinstance(exc, UpstreamError):
                exc.retryable = False
            self._forget(tab)
            await self._checkin(tab)
            raise
        else:
            return tab, base

    def _enforce_stream_deadlines(self, req: ChatRequest, elapsed: float,
                                  *, got_first: bool, working: bool = False) -> None:
        """Raise when the stream exceeds the overall or first-token deadlines."""
        if elapsed > req.timeout:
            message = "assistant reply timed out"
            raise UpstreamTimeout(message)
        if not got_first and not working and elapsed > req.first_token_timeout:
            message = "no first token from assistant"
            raise UpstreamTimeout(message)

    @staticmethod
    def _raise_if_stalled(elapsed: float, st: dict[str, Any]) -> None:
        """Raise when the upstream workspace is stuck connecting."""
        if elapsed > STALL_GIVE_UP and any(h in st.get("tail", "") for h in dom.STALL_HINTS):
            message = "upstream workspace is stuck connecting"
            raise UpstreamTimeout(message)

    @staticmethod
    def _stream_settled(st: dict[str, Any], stable: int) -> bool:
        """True when the reply has been stable long enough to finalise."""
        return (not st.get("generating") and stable >= STABLE_POLLS_DONE) or stable >= STABLE_POLLS_FORCE

    async def _finish_stream(self, tab: Tab, account: Account, req: ChatRequest,
                             *, finished: bool) -> None:
        """Persist/release the tab after the stream ends."""
        # Only a named conversation is kept: an anonymous one can never be
        # continued, so holding it would just keep the tab from counting as fresh.
        if finished and req.conversation_hint:
            url = ""
            for _ in range(10):
                url = await self._href(tab)
                if is_thread_url(url):
                    break
                await asyncio.sleep(0.2)
            self._save_hot(tab, account, req, url if is_thread_url(url) else "")
            if tab.thread_url:
                log.info("saved hot page")
            else:
                log.info("reply finished but the thread url was not ready yet")
        else:
            self._forget(tab)
        await self._checkin(tab)
        self.prewarm(account)

    async def _reject_previous_thread(self, tab: Tab, base: dict[str, Any]) -> None:
        """Refuse a first reply that arrived on the thread the request left."""
        previous = base.get("previousUrl") or ""
        if not (previous and is_thread_url(previous)):
            return
        current = await self._href(tab)
        if current and (urlsplit(current).path.rstrip("/")
                        == urlsplit(previous).path.rstrip("/")):
            message = "the page went back to the previous thread; its reply was discarded"
            raise UpstreamError(message)

    async def _poll_reply(self, tab: Tab, base: dict[str, Any],
                          req: ChatRequest) -> AsyncIterator[str]:
        """Yield each new reply snapshot until the reply is finished.

        Ends without a final yield when the request is cancelled; raises
        ``UpstreamTimeout`` on timeouts and a stalled page. The caller owns
        the tab's checkin via ``_finish_stream``.
        """
        base_count = base.get("agentCount", 0)
        started = time.monotonic()
        last: str | None = None
        stable, got_first, working = 0, False, False
        while True:
            if req.cancel and req.cancel.is_set():
                return
            elapsed = time.monotonic() - started
            self._enforce_stream_deadlines(req, elapsed, got_first=got_first, working=working)
            await asyncio.sleep(POLL_INTERVAL)
            st = await self._state(tab)
            working = bool(st.get("generating") or st.get("subagentWorking"))
            if st.get("approval"):
                await self._deny_approvals(tab)
                continue
            text = st.get("lastText", "")
            # Only a NEW bubble counts: a text change in an existing bubble
            # is the previous reply still rendering, never this request's.
            is_new = st.get("agentCount", 0) > base_count
            if is_new and not got_first:
                await self._reject_previous_thread(tab, base)
            if not is_new or not text:
                if not got_first and not working and elapsed > 12.0:
                    tail = st.get("tail", "")
                    if notice := page_limit(tail):
                        log.warning("page-level quota notice blocked chat reply: %s", notice)
                        raise UpstreamQuotaError(
                            f"Tài khoản Muse AI đã hết hạn mức: {notice}",
                            cooldown_until=limit_reset(notice),
                            provider_code=quota_provider_code(notice), muse_message=notice,
                        )
                    if tab.quota_note and st.get("threadId") is None:
                        log.warning("chat stayed on /thread/new with quota hint: %s", tab.quota_note[:200])
                        raise UpstreamQuotaError(
                            f"Tài khoản Muse AI bị chặn gửi tin nhắn (hết hạn mức / limit reached): {tab.quota_note[:160]}",
                            cooldown_until=limit_reset(tab.quota_note),
                            provider_code=quota_provider_code(tab.quota_note), muse_message=tab.quota_note,
                        )
                self._raise_if_stalled(elapsed, st)
                continue
            got_first = True
            if text != last:
                last, stable = text, 0
                yield text
                continue
            stable += 1
            if self._stream_settled(st, stable):
                _prompt_debug(
                    f"reply done agent_count={st.get('agentCount')} "
                    f"bubble_index={(st.get('agentCount') or 1) - 1} "
                    f"final_len={len(text)}")
                return

    async def chat_stream(self, account: Account, req: ChatRequest) -> AsyncIterator[str]:
        _prompt_debug(f"request mode=stream hint_present={bool(req.conversation_hint)}")
        tab, base = await self._begin_chat(account, req)
        deltas = SnapshotDeltas()
        final = ""
        finished = False
        try:
            async for text in self._poll_reply(tab, base, req):
                final = text
                delta = deltas.feed(text)
                if delta:
                    yield delta
            finished = not (req.cancel and req.cancel.is_set())
            if finished:
                tail = deltas.finish(final)
                if tail is None:
                    # The page replaced text the client already received; an
                    # append-only stream cannot retract it.
                    log.warning("final reply diverges from the streamed text; keeping the streamed prefix")
                elif tail:
                    yield tail
        except CDPError as exc:
            await self._close_tab(tab)
            message = "browser error while reading conversation"
            failure = UpstreamError(message)
            failure.retryable = False
            raise failure from exc
        except UpstreamError as exc:
            # _begin_chat already invoked send. No token does not prove no submission.
            exc.retryable = False
            raise
        finally:
            await self._finish_stream(tab, account, req, finished=finished)

    async def chat_complete(self, account: Account, req: ChatRequest) -> str:
        """The final reply snapshot itself, not a join of streamed deltas."""
        _prompt_debug(f"request mode=complete hint_present={bool(req.conversation_hint)}")
        tab, base = await self._begin_chat(account, req)
        final = ""
        finished = False
        try:
            async for text in self._poll_reply(tab, base, req):
                final = text
            finished = not (req.cancel and req.cancel.is_set())
        except CDPError as exc:
            await self._close_tab(tab)
            message = "browser error while reading conversation"
            failure = UpstreamError(message)
            failure.retryable = False
            raise failure from exc
        except UpstreamError as exc:
            # _begin_chat already invoked send. No token does not prove no submission.
            exc.retryable = False
            raise
        else:
            return final
        finally:
            await self._finish_stream(tab, account, req, finished=finished)

    # ------------------------------------------------------------ warm threads
    _WARM_REPLY_TIMEOUT = 90.0
    _WARM_RETRY_DELAY = 60.0
    _WARM_MAX_FAILED_ROUNDS = 3

    def prewarm(self, account: Account) -> None:
        """Top up ``account``'s warm threads in the background (``MUSE2API_WARM_THREADS``)."""
        if self.settings.warm_threads <= 0 or self._browser is None:
            return
        task = self._warming.get(account.id)
        if task and not task.done():
            return
        self._warming[account.id] = asyncio.create_task(self._fill_warm(account))

    async def _fill_warm(self, account: Account) -> None:
        """Warm the missing threads in parallel, round after round, until the account has
        enough. A failed round (a cold page load often times out) is retried after a
        pause, up to ``_WARM_MAX_FAILED_ROUNDS`` in a row."""
        failed = 0
        while True:
            batch: list[Tab] = []
            while (tab := await self._checkout_for_warming(account, len(batch))) is not None:
                batch.append(tab)
            if not batch:
                return
            results = await asyncio.gather(*(self._warm_one(account, t) for t in batch))
            if all(results):
                failed = 0
                continue
            failed += 1
            if failed >= self._WARM_MAX_FAILED_ROUNDS:
                return
            await asyncio.sleep(self._WARM_RETRY_DELAY)

    async def _warm_one(self, account: Account, tab: Tab) -> bool:
        try:
            await self._warm_up(tab)
        except Exception as exc:  # noqa: BLE001 - warmup failures are non-fatal
            self._forget(tab)
            if isinstance(exc, CDPError):
                await self._close_tab(tab)
            log.warning("warming a thread failed: %s", type(exc).__name__)
            return False
        finally:
            await self._checkin(tab)
        log.info("warm thread ready for account %s", account.id)
        return True

    def _has_warm_slot(self, tabs: list[Tab], pending: int) -> bool:
        """The account still has warm threads missing (counting ``pending`` ones)."""
        return sum(t.warm for t in tabs) + pending < self.settings.warm_threads

    def _free_slots(self, account: Account, tabs: list[Tab]) -> int:
        """Idle tabs left for warming once one tab per live request is reserved."""
        idle = len([t for t in tabs if not (t.busy or t.stale or t.session.closed)])
        limit = max(1, self.settings.account_max_concurrency)
        return idle + limit - len(tabs) - self._opening.get(account.id, 0)

    async def _checkout_for_warming(self, account: Account, pending: int = 0) -> Tab | None:
        """A tab to warm, but only while the account has warm threads missing (counting
        the ``pending`` ones being warmed) and a slot is still left for a real request."""
        async with self._tab_cond:
            tabs = [t for t in self._tabs.get(account.id, []) if not t.closed]
            if not self._has_warm_slot(tabs, pending):
                return None
            if self._free_slots(account, tabs) < 2:
                return None
        return await self._checkout(account, prefer=lambda t: not t.has_state and not t.warm)

    async def _warm_up(self, tab: Tab) -> None:
        await self._new_thread(tab)
        base = (await self._state(tab)).get("agentCount", 0)
        await self._send(tab, self.settings.warm_prompt)
        deadline = time.monotonic() + self._WARM_REPLY_TIMEOUT
        last, stable = None, 0
        while time.monotonic() < deadline:
            await asyncio.sleep(POLL_INTERVAL)
            st = await self._state(tab)
            if st.get("approval"):
                await self._deny_approvals(tab)
                continue
            text = st.get("lastText", "")
            if st.get("agentCount", 0) <= base or not text:
                continue
            if text != last:
                last, stable = text, 0
            elif not st.get("generating") and (stable := stable + 1) >= STABLE_POLLS_DONE:
                tab.warm = True
                return
        message = "no reply to the warm-up message"
        raise UpstreamTimeout(message)

    # ------------------------------------------------------------ media
    @staticmethod
    def _media_prompt(prompt: str, kind: str, size: str | None, duration: int | None = None) -> str:
        hints: list[str] = []
        if size:
            hints.append(f"aspect ratio {size}")
        if duration:
            hints.append(f"{duration} seconds long")
        verb = "Generate an image" if kind == "image" else "Generate a video"
        suffix = f" ({', '.join(hints)})" if hints else ""
        return f"{verb}{suffix}: {prompt}"

    # muse.ai posts a completion sentence ("Here's your video…") a few seconds
    # before the media attachment's blob src is ready, so a reply that is "text
    # only" right now may still be finalising. Keep waiting this long for the
    # attachment to appear/load before treating the reply as a refusal.
    _MEDIA_GRACE = MappingProxyType({"video": 240.0, "image": 15.0})
    # The timeout is soft while muse.ai is visibly still working (stop button
    # shown or attachment loading): giving up then threw away images that landed
    # a minute later, and the failover started the whole generation over.
    _OVERRUN_FACTOR = 2.5

    async def _text_only_action(self, tab: Tab, kind: str, text: str, grace: float,
                                *, denied: bool, asked: bool) -> tuple[str, str | None]:
        """Handle a text-only reply: ask once, then probe for a link, else refuse."""
        if not asked:
            # The agent often finishes with the file only in its workspace:
            # after a denied upload, after post-processing that it shows as
            # an image gallery (raw, QC crops and final mixed together), or
            # when it recognises a repeat request and points at the earlier
            # file. Asking once gets the final file attached in chat.
            log.info("%s not attached (%s); asking for it in chat", kind,
                     "denied approval" if denied else "text-only reply")
            await self._send(tab, f"Please attach the final {kind} file here in "
                                  "the chat" + (" instead of uploading it." if denied
                                                else ", as a single attachment."))
            return "ask", None
        probe: dict[str, Any] = await tab.session.evaluate(dom.LAST_BUBBLE_MEDIA) or {}
        links = [str(link) for link in cast(list[Any], probe.get("links", [])) if link]
        url = self._pick_media_url(links, kind)
        if url:
            log.info("%s delivered as link in text bubble", kind)
            return "link", url
        log.info("%s: no media after %.0fs grace; link_count=%d", kind, grace, len(links))
        return "refuse", text

    async def _enrich_muse_error(self, tab: Tab, failure: UpstreamRefused) -> UpstreamRefused:
        """Best-effort read of Muse's task detail modal to attach the exact error code."""
        try:
            raw = await tab.session.evaluate(
                dom.READ_MUSE_ERROR_DETAIL, await_promise=True, timeout=4.0,
            )
        except Exception:
            return failure
        if not isinstance(raw, str) or not raw:
            return failure
        detail = extract_muse_error(raw)
        notice = raw if is_quota_code(detail.get("code")) else page_limit(raw)
        if failure.code == "upstream_quota_exhausted":
            # The reply already said it; the dialog can only add the exact code and the reset time.
            if notice:
                if is_quota_code(detail.get("code")):
                    failure.provider_code = detail["code"]
                failure.cooldown_until = failure.cooldown_until or limit_reset(notice)
            return failure
        words = failure.muse_message or detail.get("message")
        if notice:
            better = quota_failure(notice, detail)
        elif failure.code != "video_outcome_unknown" and is_service_overloaded(raw, detail, named_only=True):
            if failure.code == "upstream_overloaded" and not detail.get("code") and not detail.get("message"):
                return failure
            kind = "image" if failure.code == "image_not_generated" else "video"
            better = overloaded_failure(raw, kind=kind, detail=detail)
        elif not detail.get("code") and not detail.get("message"):
            return failure
        else:
            base_msg = failure.message.split(" — Muse: ", 1)[0]
            better = UpstreamRefused(
                format_muse_error(base_msg, detail),
                code=failure.code,
                provider_code=detail.get("code"),
            )
            better.acceptance = failure.acceptance
        # The page also holds the prompt, so the reply alone tells what Muse said and
        # whether something may have been made.
        if better.code != failure.code:
            unsure = failure.code == "video_outcome_unknown" or may_exist(failure.muse_message or "")
            better.acceptance = None if unsure else "not_created"
            better.retryable = not unsure and better.code == "upstream_quota_exhausted"
        better.muse_message = UpstreamRefused(muse_message=words).muse_message
        return better

    @staticmethod
    def _mind_first_reply(failure: UpstreamRefused, ctx: dict[str, Any], text: str, kind: str) -> UpstreamRefused:
        """After "please attach the file" the first reply may have left one in the workspace.
        A limit reached since then does not undo it, so no other account may start over."""
        if (ctx["asked"] and failure.code not in ("content_refused", "missing_reference")
                and not says_nothing_made(text, kind)):
            failure.acceptance, failure.retryable = None, False
        return failure

    async def _settle_text_only(self, tab: Tab, st: dict[str, Any], kind: str,
                                ctx: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        """Wait out text-only replies; ask once, then probe links or refuse."""
        text = st.get("lastText", "")
        if not (st.get("agentCount", 0) > ctx["base_count"] and text
                and not st.get("generating") and not st.get("subagentWorking")):
            ctx["text_done_at"] = None
            return "continue", None
        if ctx["text_done_at"] is None:
            ctx["text_done_at"] = time.monotonic()
        settled = time.monotonic() - ctx["text_done_at"]
        if kind in ("image", "video") and (
                failure := text_failure(text, kind=kind, refs=ctx.get("refs", 0))):
            # Fail fast once the error reply settles (no need to wait 90s or ask to attach).
            if settled < min(ctx["grace"], 3.0):
                return "continue", None
            if tab is not None and failure.provider_code in (None, "weekly_limit", "quota_exceeded", "service_overloaded"):
                failure = await self._enrich_muse_error(tab, failure)
            log.warning("%s failed with explicit upstream text error (%s%s)",
                        kind, failure.code,
                        f" / {failure.provider_code}" if failure.provider_code else "")
            raise BrowserDriver._mind_first_reply(failure, ctx, text, kind)
        if settled < ctx["grace"]:
            return "continue", None
        action, payload = await self._text_only_action(
            tab, kind, text, ctx["grace"], denied=ctx["denied"], asked=ctx["asked"])
        if action == "ask":
            ctx["asked"] = True
            ctx["text_done_at"] = None
            ctx["base_count"] = st.get("agentCount", 0)
            return "continue", None
        if action == "link":
            return "link", {"src": payload, "kind": kind}
        if kind in ("image", "video"):
            base_msg = (
                "Muse AI chỉ trả lời bằng chữ, chưa nhận được ảnh."
                if kind == "image"
                else "Muse AI chỉ trả lời bằng chữ, chưa nhận được video."
            )
            detail = extract_muse_error(text)
            # The wait is over: a promised file never came, but the reply can still name the limit.
            failure = text_failure(text, kind=kind, refs=ctx.get("refs", 0), final=True) or UpstreamRefused(
                format_muse_error(base_msg, detail, raw_text=text),
                code=f"{kind}_not_generated",
                provider_code=detail.get("code"),
                muse_message=text,
            )
            if tab is not None and failure.provider_code in (None, "weekly_limit", "quota_exceeded", "service_overloaded"):
                failure = await self._enrich_muse_error(tab, failure)
            raise BrowserDriver._mind_first_reply(failure, ctx, text, kind)
        message = "upstream replied with text only"
        raise UpstreamRefused(message)

    @staticmethod
    def _fresh_attachment(new_atts: list[Any], kind: str) -> dict[str, Any] | None:
        """First ready attachment of ``kind``, or None."""
        for a in new_atts:
            if not isinstance(a, dict):
                continue
            d = cast(dict[str, Any], a)
            if d.get("src") and d.get("kind") == kind:
                return d
        return None

    @staticmethod
    def _has_pending_attachment(new_atts: list[Any], kind: str) -> bool:
        """An attachment node for ``kind`` is present but its blob src is not ready."""
        for a in new_atts:
            if isinstance(a, dict) and kind in (cast(dict[str, Any], a).get("tid") or ""):
                return True
        return False

    async def _close_dialog(self, tab: Tab) -> None:
        with contextlib.suppress(CDPError, TimeoutError):
            closed = await tab.session.evaluate(dom.CLOSE_DIALOG, timeout=5.0)
            if not closed:
                await tab.session.send("Input.dispatchKeyEvent", {
                    "type": "keyDown", "key": "Escape", "code": "Escape",
                })
                await tab.session.send("Input.dispatchKeyEvent", {
                    "type": "keyUp", "key": "Escape", "code": "Escape",
                })

    async def _open_lazy_video(self, tab: Tab, att_index: int) -> dict[str, Any] | None:
        """Click a lazy-loaded video card and extract the <video> blob from its lightbox."""
        opened = await tab.session.evaluate(dom.open_video_card(att_index), timeout=5.0)
        if not opened:
            return None
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            await asyncio.sleep(0.4)
            with contextlib.suppress(CDPError, TimeoutError):
                vid = await tab.session.evaluate(dom.DIALOG_VIDEO, timeout=5.0)
                if isinstance(vid, dict) and vid.get("src"):
                    return {
                        "kind": "video",
                        "src": vid["src"],
                        "w": vid.get("w", 0),
                        "h": vid.get("h", 0),
                        "_from_dialog": True,
                    }
        await self._close_dialog(tab)
        return None

    async def _step_media(self, tab: Tab, st: dict[str, Any], kind: str,
                          ctx: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        """Advance one media-wait iteration; returns (action, payload)."""
        new_atts = st.get("attachments", [])[ctx["base_atts"]:]
        fresh = self._fresh_attachment(new_atts, kind)
        if fresh is not None:
            return "fresh", fresh
        if kind == "video":
            lazy_tried: dict[int, float] = ctx["lazy_tried_at"]
            for offset, a in enumerate(new_atts):
                if not isinstance(a, dict):
                    continue
                is_lazy = bool(a.get("lazyVideo")) or (
                    "video" in (a.get("tid") or "") and a.get("kind") == "image" and bool(a.get("src"))
                )
                if not is_lazy:
                    continue
                att_idx = ctx["base_atts"] + offset
                now = time.monotonic()
                if now - lazy_tried.get(att_idx, 0.0) >= 5.0:
                    lazy_tried[att_idx] = now
                    vid = await self._open_lazy_video(tab, att_idx)
                    if vid is not None:
                        return "fresh", vid
        ctx["busy"] = (
            bool(st.get("generating"))
            or bool(st.get("subagentWorking"))
            or self._has_pending_attachment(new_atts, kind)
        )
        # An attachment node for this kind is on the page but its (blob) src
        # has not loaded yet -> media is still finalising, keep waiting.
        if self._has_pending_attachment(new_atts, kind):
            ctx["text_done_at"] = None
            if st.get("generating"):
                ctx["pending_since"] = None
            else:
                now = time.monotonic()
                if ctx.get("pending_since") is None:
                    ctx["pending_since"] = now
                elif now - ctx["pending_since"] >= 120.0:
                    log.warning("%s attachment stayed pending >120s after generation finished", kind)
                    message = f"{kind} attachment did not expose a downloadable media stream"
                    raise UpstreamTimeout(message)
            return "continue", None
        ctx["pending_since"] = None
        return await self._settle_text_only(tab, st, kind, ctx)

    def _wait_expired(self, elapsed: float, timeout: float, ctx: dict[str, Any]) -> bool:
        """The wait has run out and media is not visibly still finishing."""
        return elapsed >= timeout and not (ctx["busy"] and elapsed < timeout * self._OVERRUN_FACTOR)

    async def _wait_media(self, tab: Tab, base: dict[str, Any], kind: str, timeout: float,
                          *, on_progress: ProgressCallback | None,
                          cancel: asyncio.Event | None) -> dict[str, Any]:
        ctx: dict[str, Any] = {
            "base_atts": len(base.get("attachments", [])),
            "base_count": base.get("agentCount", 0),
            "refs": base.get("imageReferences", 0),
            "grace": self._MEDIA_GRACE.get(kind, 8.0),
            "denied": False,
            "asked": False,
            "text_done_at": None,
            "busy": False,
            "lazy_tried_at": {},
            "pending_since": None,
        }
        stalled_since: float | None = None
        observed_thread = None
        started = time.monotonic()
        while True:
            elapsed = time.monotonic() - started
            if self._wait_expired(elapsed, timeout, ctx):
                break
            if cancel and cancel.is_set():
                raise asyncio.CancelledError
            await asyncio.sleep(0.6)
            st = await self._media_state(tab)
            observed = st.get("threadId")
            if isinstance(observed, str) and observed != "new" and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", observed):
                if observed_thread is None:
                    # Useful for a later manual lookup but *not* a job id.
                    observed_thread = observed
                    note_media_phase(observedThreadId=observed)
                elif observed != observed_thread:
                    tab.stale = True
                    changed = UpstreamTimeout("Media conversation changed; do not replay.",
                                              code="media_submission_unknown")
                    changed.retryable = False
                    raise changed
            if st.get("profileRequired") is True:
                # The first click may have succeeded. Never resubmit to get
                # past a profile prompt that appeared afterwards.
                tab.stale = True
                failure = UpstreamTimeout("Cần hoàn tất hồ sơ Muse; đối soát tác vụ trước khi gửi lại.",
                                          code="media_submission_unknown")
                failure.retryable = False
                raise failure
            if st.get("approval"):
                await self._deny_approvals(tab)
                ctx["denied"], ctx["text_done_at"] = True, None
                continue
            if on_progress:
                on_progress(min(95, int(elapsed / timeout * 100)))
            outcome, payload = await self._step_media(tab, st, kind, ctx)
            if outcome in ("fresh", "link"):
                return payload  # type: ignore[return-value]  # payload non-None for these outcomes
            if kind in ("image", "video"):
                stalled = (not ctx["busy"] and not ctx["asked"]
                           and st.get("agentCount", 0) <= ctx["base_count"]
                           and any(h in (st.get("tail") or "") for h in dom.STALL_HINTS))
                if not stalled:
                    stalled_since = None
                elif stalled_since is None:
                    stalled_since = elapsed
                elif elapsed - stalled_since >= STALL_GIVE_UP:
                    tab.stale = True
                    log.warning("%s workspace stalled %.0fs after send, no response", kind, elapsed)
                    label = "ảnh" if kind == "image" else "video"
                    failure = UpstreamTimeout(
                        f"Muse AI kẹt kết nối sau khi gửi yêu cầu tạo {label}. Kiểm tra lịch sử trước khi thử lại.",
                        code=f"{kind}_workspace_stalled",
                    )
                    failure.retryable = False
                    raise failure
        if ctx["busy"]:
            log.warning("%s still generating after %.0fs; giving up", kind, elapsed)
        if kind == "image":
            if not ctx["busy"]:
                tab.stale = True
            log.warning("image wait expired: elapsed=%.1fs limit=%.1fs busy=%s asked=%s pending=%s",
                        elapsed, timeout, ctx["busy"], ctx["asked"], ctx["pending_since"] is not None)
            reason = "Muse AI vẫn đang tạo ảnh" if ctx["busy"] else "Chưa nhận được ảnh từ Muse AI"
            failure = UpstreamTimeout(f"{reason} sau {elapsed:.0f} giây. Kiểm tra lịch sử trước khi gửi lại.",
                                      code="image_wait_expired")
        else:
            failure = UpstreamTimeout(f"Chưa nhận được video sau {elapsed:.0f} giây. Kiểm tra lịch sử trước khi gửi lại.",
                                      code="video_wait_expired")
        failure.retryable = False
        raise failure

    _VIDEO_EXT = (".mp4", ".webm", ".mov", ".m4v")
    _IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif")
    # Only fully qualified provider domains from the legacy media host list.
    # Strings such as "cdn.muse" in a path/query are *not* origin evidence.
    _MEDIA_HOSTS = ("videodelivery.net", "cloudflarestream.com", "cloudflarestorage.com",
                    "amazonaws.com", "storage.googleapis.com", "blob.core.windows.net")
    _MEDIA_PATHS = ("/media/", "/download", "/dl/", "/video", "/attachment", "/files/")

    @classmethod
    def _media_origin(cls, url: str) -> str | None:
        if (not isinstance(url, str) or not url or len(url) > 8192 or "\\" in url
                or any(ord(c) < 33 or ord(c) == 127 for c in url)):
            return None
        blob = url.startswith("blob:")
        try:
            parsed = urlsplit(url[5:] if blob else url)
            host = parsed.hostname or ""
            if (parsed.scheme != "https" or parsed.port not in (None, 443)
                    or parsed.username is not None or parsed.password is not None
                    or not re.fullmatch(r"[A-Za-z0-9.-]+", host)):
                return None
        except ValueError:
            return None
        trusted = host in ("muse.ai", "www.muse.ai")
        if not blob:
            trusted |= any(host == base or host.endswith("." + base) for base in cls._MEDIA_HOSTS)
        return "https://" + host if trusted else None

    @classmethod
    def _pick_media_url(cls, links: list[str], kind: str) -> str | None:
        """Best media URL from a reply bubble, or None if nothing looks like one."""
        exts = cls._VIDEO_EXT if kind == "video" else cls._IMAGE_EXT

        def score(u: str) -> int:
            low = u.lower()
            path = low.split("?", 1)[0].split("#", 1)[0]
            if kind == "video" and path.endswith(cls._IMAGE_EXT):
                return 0
            if u.startswith("blob:") or path.endswith(exts):
                return 3
            if any(h in low for h in cls._MEDIA_HOSTS):
                return 2
            if any(seg in low for seg in cls._MEDIA_PATHS):
                return 1
            return 0

        cands = [u for u in links if cls._media_origin(u)]
        cands.sort(key=score, reverse=True)
        return cands[0] if cands and score(cands[0]) > 0 else None

    async def _download(self, tab: Tab, att: dict[str, Any], kind: str) -> MediaResult:
        limit = MAX_VIDEO_BYTES if kind == "video" else MAX_IMAGE_BYTES
        try:
            origin = self._media_origin(att.get("src", ""))
            if origin is None:
                raise UpstreamRefused("Unverified media origin. Inspect the existing result; do not resubmit.",
                                      code="media_download_unverified")
            res: dict[str, Any] = await tab.session.evaluate(
                dom.fetch_as_base64(att["src"], origin, limit), await_promise=True, timeout=300,
            )
        finally:
            if att.get("_from_dialog"):
                await self._close_dialog(tab)
        if not (res or {}).get("ok"):
            message = f"failed to download generated {kind}"
            raise UpstreamError(message)
        mime = res.get("mime") or ("video/mp4" if kind == "video" else "image/png")
        encoded = res.get("b64")
        if not isinstance(encoded, str) or not 0 < len(encoded) <= ((limit + 2) // 3) * 4:
            raise UpstreamRefused("Missing or oversized media result.", code="media_download_unverified")
        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError:
            raise UpstreamRefused("Invalid media response.", code="media_download_unverified") from None
        if len(data) > limit:
            raise UpstreamRefused("Oversized media result.", code="media_download_unverified")
        if kind == "video":
            if data[4:8] == b"ftyp" and data[8:12] not in (b"avif", b"avis", b"heic", b"mif1"):
                mime = "video/mp4"
            elif data.startswith(b"\x1a\x45\xdf\xa3"):
                mime = "video/webm"
            else:
                raise UpstreamError("Expected a video stream, received a preview or invalid media")
        media_kind = cast(Literal["image", "video"], kind)
        return MediaResult(data=data, mime=mime, kind=media_kind,
                           width=att.get("w") or None, height=att.get("h") or None)

    async def _generate(self, account: Account, prompt: str, images: list[InputImage],
                        kind: str, timeout: float, *,
                        on_progress: ProgressCallback | None,
                        cancel: asyncio.Event | None) -> MediaResult:
        # Media always starts a fresh thread, so keep tabs holding a chat (or a warm
        # thread) for chats.
        tab = await self._checkout(account, prefer=lambda t: not t.has_state and not t.warm)
        try:
            base = await self._prepare(tab, prompt, images)
            base["imageReferences"] = sum(img.mime.startswith("image/") for img in images)
            try:
                att = await self._wait_media(
                    tab, base, kind, timeout, on_progress=on_progress, cancel=cancel,
                )
                return await self._download(tab, att, kind)
            except (AccountUnavailable, UpstreamAuthError, UpstreamProxyError, UpstreamQuotaError) as exc:
                # Browser account signals after sending may come from an expired
                # tab, an old reply, or a download, not rejection of this job.
                tab.stale = True
                failure = UpstreamTimeout(
                    "Chưa xác minh được yêu cầu media đã được nhận hay chưa.",
                    code="media_submission_unknown",
                )
                failure.retryable = False
                raise failure from exc
        except (CDPError, ConnectionError, TimeoutError) as exc:
            await self._close_tab(tab)
            failure = UpstreamTimeout(
                "Chưa xác minh được kết quả tạo media. Kiểm tra lịch sử trước khi gửi lại.",
                code="media_submission_unknown",
            )
            failure.retryable = False
            raise failure from exc
        finally:
            await self._checkin(tab)

    async def generate_image(self, account: Account, req: ImageRequest) -> list[MediaResult]:
        if req.model in MEDIA_V2:
            return [await media_v2.generate(self, account, req)]
        prompt = self._media_prompt(req.prompt, "image", req.size)
        results: list[MediaResult] = []
        for _ in range(max(1, req.n)):
            try:
                r = await self._generate(
                    account, prompt, req.reference_images, "image", req.timeout,
                    on_progress=req.on_progress, cancel=req.cancel,
                )
            except (UpstreamError, ConnectionError, TimeoutError, CDPError) as exc:
                if results:
                    raise UpstreamRefused("Chỉ tạo được một phần bộ ảnh. Không gửi lại cả bộ để tránh trùng phí.",
                                          code="image_partial",
                                          muse_message=getattr(exc, "muse_message", None)) from exc
                if isinstance(exc, CDPError):
                    raise ConnectionError("Không kết nối được với dịch vụ ảnh.") from exc
                raise
            r.revised_prompt = req.prompt
            results.append(r)
        return results

    async def generate_video(self, account: Account, req: VideoRequest) -> MediaResult:
        if req.model in MEDIA_V2:
            return await media_v2.generate(self, account, req)
        prompt = self._media_prompt(req.prompt, "video", req.size, req.duration)
        images = [InputImage(r.data, r.mime) for r in req.references] if req.references else (
            [req.first_frame] if req.first_frame else []
        )
        return await self._generate(
            account, prompt, images, "video", req.timeout,
            on_progress=req.on_progress, cancel=req.cancel,
        )

    # ------------------------------------------------------------ session
    def _live_tabs(self, account: Account) -> list[Tab]:
        """Tabs of ``account`` that are still open and not stale."""
        return [t for t in self._tabs.get(account.id, [])
                if not (t.closed or t.stale or t.session.closed)]

    def _retire_tabs(self, account: Account) -> list[Tab]:
        """Mark every tab stale and return the idle ones for immediate close."""
        tabs = self._tabs.get(account.id, [])
        idle: list[Tab] = []
        for tab in tabs:
            tab.stale = True
            if not tab.busy:
                idle.append(tab)
        return idle

    async def renew_session(self, account: Account) -> SessionInfo:
        return await self.renew_session_checked(account, lambda: False)

    async def renew_session_checked(self, account: Account, stale: Callable[[], bool]) -> SessionInfo:
        info = await muse.renew_session(
            account.cookies, wake_vm=False, proxy=self.resolve_proxy(account)
        )
        # Cookies live in the account's browser context, so writing the rotated ones
        # through any open tab updates every tab and keeps hot and warm pages alive.
        async with self._tab_cond:
            if stale():
                return info
            live = self._live_tabs(account)
        if live:
            rotated = account.model_copy(update={
                "cookies": {**account.cookies, **info.cookies},
                "cookie_expires": {**account.cookie_expires, **info.cookie_expires},
            })
            with contextlib.suppress(CDPError, TimeoutError):
                await self._set_cookies(live[0].session, rotated)
                return info
        # Otherwise retire the account's tabs so new ones load the rotated cookies; a
        # tab in the middle of a request is closed when it is checked back in.
        async with self._tab_cond:
            if stale():
                return info
            idle = self._retire_tabs(account)
        for tab in idle:
            await self._close_tab(tab)
        return info

    # ------------------------------------------------------------ quota
    _QUOTA_CLICK_TIMEOUT = 8.0
    _QUOTA_READ_TIMEOUT = 12.0
    _ESCAPE_PAUSE = 0.1
    """Lets the UI finish closing before the next key or click."""

    def forget_quota(self, account_id: str) -> None:
        """Drop the cached snapshot so the next ``quota`` call reads the page again."""
        self._quota_cache.pop(account_id, None)

    def _cached_quota(self, account_id: str) -> dict[str, Any] | None:
        hit = self._quota_cache.get(account_id)
        if hit and time.time() - hit["fetched_at"] < quota_cache_seconds():
            return dict(hit)
        return None

    async def quota(self, account: Account) -> dict[str, Any]:
        """Read Settings -> Usage on an idle tab of ``account``.

        Returns ``plan``, ``weekly_used_pct``, ``resets_at``, ``extra_left``, ``found``,
        ``source`` ("browser") and ``fetched_at``. Cached per account for
        ``MUSE2API_QUOTA_CACHE_S`` (30 min) so the dashboard cannot hammer muse.ai;
        ``forget_quota`` bypasses it. Raises ``AccountBusy`` rather than touch a tab
        that is serving a request."""
        if hit := self._cached_quota(account.id):
            return hit
        async with self._quota_locks.setdefault(account.id, asyncio.Lock()):
            if hit := self._cached_quota(account.id):
                return hit
            tab = await self._checkout_idle(account)
            try:
                parsed = await self._read_quota(tab)
            except CDPError as exc:
                await self._close_tab(tab)
                message = "browser error while reading quota"
                raise UpstreamError(message) from exc
            finally:
                await self._checkin(tab)
            snapshot = {**parsed, "source": "browser", "fetched_at": time.time()}
            self._quota_cache[account.id] = snapshot
            return dict(snapshot)

    def _idle_tabs(self, tabs: list[Tab]) -> list[Tab]:
        """Tabs that are free for checkout."""
        return [t for t in tabs if not (t.busy or t.stale or t.session.closed)]

    @staticmethod
    def _first_free_idle(idle: list[Tab]) -> Tab:
        """Prefer a tab without a conversation; the dialog does not navigate anyway."""
        return next((t for t in idle if not t.has_state), idle[0])

    def _all_busy(self, tabs: list[Tab], account: Account) -> bool:
        """Every tab is serving or opening; a quota read must not take one over."""
        return any(t.busy for t in tabs) or bool(self._opening.get(account.id))

    async def _checkout_idle(self, account: Account) -> Tab:
        """An idle tab of ``account`` without waiting; a fresh tab only when the account
        has none open or opening. Raises ``AccountBusy`` when every tab is in use."""
        async with self._tab_cond:
            tabs = [t for t in self._tabs.get(account.id, []) if not t.closed]
            idle = self._idle_tabs(tabs)
            if idle:
                tab = self._first_free_idle(idle)
                tab.busy = True
                return tab
            if self._all_busy(tabs, account):
                message = (
                    f"account '{account.id}' is serving a request; "
                    "try the quota again when it is idle"
                )
                raise AccountBusy(message)
        return await self._checkout(account, prefer=lambda t: not t.has_state)

    async def _click_js(self, tab: Tab, expr: str) -> bool:
        """Click the centre of the element ``expr`` locates, waiting for it to appear."""
        deadline = time.monotonic() + self._QUOTA_CLICK_TIMEOUT
        while True:
            pt = await tab.session.evaluate(expr)
            if isinstance(pt, dict) and "x" in pt and "y" in pt:
                for kind in ("mousePressed", "mouseReleased"):
                    await tab.session.send("Input.dispatchMouseEvent", {
                        "type": kind, "x": pt["x"], "y": pt["y"], "button": "left",
                        "clickCount": 1})
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.15)

    async def _escape(self, tab: Tab) -> None:
        for _ in range(2):
            for kind in ("keyDown", "keyUp"):
                await tab.session.send("Input.dispatchKeyEvent", {
                    "type": kind, "key": "Escape", "code": "Escape",
                    "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27})
            await asyncio.sleep(self._ESCAPE_PAUSE)

    async def _poll_quota_dialog(self, tab: Tab) -> dict[str, Any]:
        """Poll the open settings dialog until it shows a usage percentage or times out."""
        deadline = time.monotonic() + self._QUOTA_READ_TIMEOUT
        while True:
            parsed = dom.parse_usage_text(await tab.session.evaluate(dom.QUOTA_DIALOG_TEXT))
            if parsed["found"] or time.monotonic() >= deadline:
                return parsed
            await asyncio.sleep(0.2)

    async def _close_settings_dialog(self, tab: Tab) -> None:
        """Close the settings dialog; retire the tab if it will not close."""
        try:
            await self._escape(tab)
            if await tab.session.evaluate(dom.QUOTA_DIALOG_TEXT):
                tab.stale = True
        except Exception:  # noqa: BLE001 - retiring the tab is the safe fallback
            tab.stale = True
        if tab.stale:
            log.warning("settings dialog stayed open on a tab of %s; retiring it",
                        tab.account_id)

    async def _read_quota(self, tab: Tab) -> dict[str, Any]:
        page: dict[str, Any] = await tab.session.evaluate(dom.PAGE_STATE) or {}
        if not page.get("hasInput"):  # a fresh tab is still on about:blank
            await self._new_thread(tab)
        await self._escape(tab)  # a menu left open would swallow the first click
        try:
            if not await self._click_js(tab, dom.QUOTA_SETTINGS_ENTRY):
                return {**dom.parse_usage_text(""), "error": "settings entry not found"}
            if not await self._click_js(tab, dom.QUOTA_MENU_ITEM):
                return {**dom.parse_usage_text(""), "error": "settings menu item not found"}
            return await self._poll_quota_dialog(tab)
        finally:
            # Never hand a tab back with the dialog open: close it, and retire the
            # tab when that did not work.
            await self._close_settings_dialog(tab)

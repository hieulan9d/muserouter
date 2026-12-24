"""Gemini web chat, images and video: its own accounts and gateway, kept apart from the Muse pool.

The Muse pool drives readiness probes, proxies, renewals and media checks that mean
nothing for a Gemini profile, so a Gemini account never enters it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from ..accounts.model import Account, AccountStatus
from ..accounts.pool import AccountPool
from ..accounts.store import JsonAccountStore
from ..config import Settings
from ..drivers.gemini.driver import GeminiDriver
from ..errors import (
    InvalidRequest,
    Muse2APIError,
    NoAccountAvailable,
    UpstreamAuthError,
    UpstreamQuotaError,
)
from .error_report import ErrorReport
from .events import EventBus
from .gateway import Gateway

log = logging.getLogger(__name__)

TICK = 20.0
REREAD_AFTER = 600.0
"""How old the usage figures of an account in use may get."""
RECHECK = 6 * 3600.0
"""A hidden account is looked at this often even if its allowance resets later."""
UNKNOWN_RESET = 3600.0
GRACE = 60.0


class GeminiPool(AccountPool):
    """Running out of video or images leaves the account available for the rest."""

    def _apply_result(self, acc: Account, error: BaseException | None) -> None:
        if not isinstance(error, UpstreamQuotaError):
            super()._apply_result(acc, error)
            return
        if error.image_only:
            # Nothing tells when images come back, so the account is simply tried again later.
            acc.fail_count += 1
            acc.last_error = str(error)[:500]
            block_kind(acc, "image", self.wall_time() + UNKNOWN_RESET)
            return
        quota = acc.meta.setdefault("quota", {})
        if error.video_only:
            acc.fail_count += 1
            acc.last_error = str(error)[:500]
            quota["video_locked"] = True
            # Until the usage page has told when the allowance comes back.
            block_kind(acc, "video", max(blocked_until(acc, "video"), self.wall_time() + UNKNOWN_RESET))
        else:
            super()._apply_result(acc, error)
            quota["all_used"] = True


def blocked_until(acc: Account, kind: str) -> float:
    return float((acc.meta.get("kind_blocked_until") or {}).get(kind, 0.0))


def block_kind(acc: Account, kind: str, until: float | None) -> None:
    blocks = {k: v for k, v in (acc.meta.get("kind_blocked_until") or {}).items() if k != kind}
    if until:
        blocks[kind] = until
    acc.meta["kind_blocked_until"] = blocks


class GeminiService:
    def __init__(self, settings: Settings, events: EventBus, errors: ErrorReport) -> None:
        self.settings = settings
        self.driver = GeminiDriver(settings)
        self.errors = errors
        self.pool = GeminiPool(
            JsonAccountStore(settings.data_dir / "gemini-accounts.json"),
            strategy="lru",
            max_concurrency=settings.gemini_max_tabs,
            cooldown=settings.account_cooldown,
            # A video holds its account for minutes; what comes next waits for it.
            acquire_timeout=max(settings.pool_acquire_timeout, settings.video_timeout),
        )
        self.gateway = Gateway(self.pool, self.driver, max_failover=settings.max_failover,
                               events=events)
        self._add_lock = asyncio.Lock()
        self.pool.on_error = self._on_error
        self._wake = asyncio.Event()
        self._due: set[str] = set()
        self._reading: dict[str, asyncio.Task[None]] = {}
        self._watcher: asyncio.Task[None] | None = None

    async def startup(self) -> None:
        await self.pool.load()
        await self.driver.startup()
        self._watcher = asyncio.create_task(self._watch())

    async def shutdown(self) -> None:
        tasks = [t for t in (self._watcher, *self._reading.values()) if t]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.driver.shutdown()

    async def add_account(self, label: str, profile: str | None) -> Account:
        async with self._add_lock:
            existing = self.pool.all()
            if profile and any(a.meta.get("profile") == profile for a in existing):
                message = f"profile '{profile}' already belongs to an account"
                raise InvalidRequest(message)
            ports = {a.meta.get("cdp_port") for a in existing}
            port = self.settings.gemini_cdp_port
            while port in ports:
                port += 1
            acc = Account(label=label or f"Gemini {len(existing) + 1}")
            acc.meta = {"profile": profile or acc.id, "cdp_port": port}
            if not profile:
                # A new profile serves nothing until check_account has seen it signed in.
                acc.enabled = acc.meta["signed_in"] = False
            return await self.pool.upsert(acc)

    async def check_account(self, acc: Account) -> bool:
        """Whether the account is signed in; it becomes usable again, or is taken out."""
        try:
            await self.driver.check(acc)
        except UpstreamAuthError as exc:
            acc.status, acc.last_error = AccountStatus.INVALID, str(exc)
            await self.pool.upsert(acc)
            return False
        if acc.meta.get("signed_in") is False:
            acc.enabled = True
        acc.meta["signed_in"] = True
        acc.status, acc.cooldown_until, acc.last_error = AccountStatus.ACTIVE, 0.0, None
        await self.pool.upsert(acc)
        self.reread(acc)
        return True

    # ---- quota: hide an account that ran out, bring it back once Google allows it again ----
    def _on_error(self, acc: Account, error: BaseException) -> None:
        self.errors.error("gemini", acc, error)
        if isinstance(error, UpstreamQuotaError):
            self.reread(acc)

    def reread(self, acc: Account) -> None:
        """Read the account's usage page soon, in the background."""
        self._due.add(acc.id)
        self._wake.set()

    def _needs_reading(self, acc: Account, now: float) -> bool:
        if not acc.enabled or acc.status == AccountStatus.INVALID or acc.meta.get("signed_in") is False:
            return False
        if self.pool.is_busy(acc.id):
            return False  # reading would hold up the request
        quota = acc.meta.get("quota") or {}
        if acc.id in self._due:
            return True
        if (next_check := quota.get("next_check")) is not None:
            return now >= next_check
        checked = quota.get("checked_at", 0.0)
        return acc.last_used_at > checked and now - checked > REREAD_AFTER

    async def _watch(self) -> None:
        while True:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), TICK)
            self._wake.clear()
            now = time.time()
            for acc in self.pool.all():
                if acc.id not in self._reading and self._needs_reading(acc, now):
                    self._due.discard(acc.id)
                    task = asyncio.create_task(self._read(acc))
                    self._reading[acc.id] = task
                    task.add_done_callback(lambda _, i=acc.id: self._reading.pop(i, None))
            self._due = {a.id for a in self.pool.all()
                         if a.id in self._due and (a.id in self._reading or self.pool.is_busy(a.id))}

    async def _read(self, acc: Account) -> None:
        try:
            await self.refresh_quota(acc)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not isinstance(exc, (Muse2APIError, OSError)):
                log.exception("reading the usage of Gemini account %s failed", acc.id)
            if self.pool.get(acc.id) is not acc:
                return
            if isinstance(exc, UpstreamAuthError):
                acc.status, acc.last_error = AccountStatus.INVALID, str(exc)
                self.errors.error("gemini", acc, exc)
            log.warning("no usage figures for Gemini account %s: %s", acc.id, exc)
            now = time.time()
            quota = acc.meta.setdefault("quota", {})
            quota["checked_at"] = now
            if quota.get("next_check") is not None or self._hidden(acc, now):
                quota["next_check"] = now + 600  # keep trying while it is hidden
            await self.pool.upsert(acc)

    @staticmethod
    def _hidden(acc: Account, now: float) -> str:
        """"all", "video" or "": what the account is out of."""
        quota = acc.meta.get("quota") or {}
        if quota.get("all_used") and acc.cooldown_until > now:
            return "all"
        return "video" if quota.get("video_locked") and blocked_until(acc, "video") > now else ""

    async def refresh_quota(self, acc: Account) -> None:
        """Read what is left, then hide the account or bring it back accordingly."""
        read = await self.driver.read_quota(acc)
        if self.pool.get(acc.id) is not acc:
            return  # removed meanwhile
        now = time.time()
        old = acc.meta.get("quota") or {}
        used, week = read.get("used"), read.get("week_used")
        locked = read["video_locked"]
        if locked is None:
            locked = bool(old.get("video_locked"))
        full = max(used or 0, week or 0) >= 100 and not read.get("overage")
        # Gemini refused a chat although the page shows something left: trust the refusal
        # until the cooldown that came with it is over.
        all_used = full or bool(old.get("all_used") and not old.get("full") and acc.cooldown_until > now)
        reset = read.get("week_resets_at" if (week or 0) > (used or 0) else "resets_at")
        until = reset + GRACE if reset and reset > now else now + UNKNOWN_RESET
        quota: dict[str, Any] = {**read, "video_locked": locked, "all_used": all_used, "full": full,
                                 "checked_at": now, "next_check": None}
        if full:
            acc.status, acc.cooldown_until = AccountStatus.COOLING, until
        elif old.get("all_used") and not all_used and acc.status == AccountStatus.COOLING:
            acc.status, acc.cooldown_until, acc.last_error = AccountStatus.ACTIVE, 0.0, None
        if locked or all_used:
            back = acc.cooldown_until if all_used else until
            quota["hidden_until"] = back
            quota["next_check"] = min(back, now + RECHECK)
        elif old.get("video_locked"):
            acc.last_error = None
        # The block outlasts the check, so that the check decides and not the clock.
        block_kind(acc, "video", until + 900 if locked else None)
        acc.meta["quota"] = quota
        self._report_change(acc, old, quota)
        await self.pool.upsert(acc)

    def _report_change(self, acc: Account, old: dict[str, Any], new: dict[str, Any]) -> None:
        def out_of(quota: dict[str, Any]) -> str:
            return "all" if quota.get("all_used") else "video" if quota.get("video_locked") else ""

        before, after = old.get("reported", ""), out_of(new)
        new["reported"] = after
        if after != before:
            self.errors.note("gemini", acc, "hidden" if after else "reopened", category="quota",
                             code=after or before, until=new.get("hidden_until") if after else None)

    def _usable(self) -> list[Account]:
        return [a for a in self.pool.all()
                if a.enabled and a.status != AccountStatus.INVALID and a.meta.get("signed_in") is not False]

    def image_error(self) -> Muse2APIError | None:
        """Why no account can make an image now: none is signed in, or they all ran out."""
        now = time.time()
        usable = self._usable()
        if not usable:
            return NoAccountAvailable("no Gemini account is ready; nothing was sent")
        back = []
        for acc in usable:
            until = max(blocked_until(acc, "image"),
                        acc.cooldown_until if self._hidden(acc, now) == "all" else 0.0)
            if until <= now:
                return None
            back.append(until)
        at = time.strftime("%H:%M %d/%m", time.localtime(min(back)))
        error = UpstreamQuotaError(f"every Gemini account is out of image quota until about {at}; nothing was sent")
        error.retryable = False
        return error

    def video_quota_error(self) -> UpstreamQuotaError | None:
        """Why no account can make a video now, if that is because they all ran out."""
        now = time.time()
        usable = self._usable()
        if not usable or not all(self._hidden(a, now) for a in usable):
            return None
        back = min((a.meta["quota"].get("hidden_until") or blocked_until(a, "video") or a.cooldown_until)
                   for a in usable)
        at = time.strftime("%H:%M %d/%m", time.localtime(back))
        error = UpstreamQuotaError(f"every Gemini account is out of video quota until about {at}; nothing was sent")
        error.retryable = False
        return error

    async def remove_account(self, acc: Account) -> None:
        async with self._add_lock:  # its port is free for a new account only once closed
            await self.driver.close_window(acc)
            await self.pool.remove(acc.id)

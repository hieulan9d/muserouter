"""Gemini web chat and video: its own accounts and gateway, kept apart from the Muse pool.

The Muse pool drives readiness probes, proxies, renewals and media checks that mean
nothing for a Gemini profile, so a Gemini account never enters it.
"""

from __future__ import annotations

import asyncio

from ..accounts.model import Account, AccountStatus
from ..accounts.pool import AccountPool
from ..accounts.store import JsonAccountStore
from ..config import Settings
from ..drivers.gemini.driver import GeminiDriver
from ..errors import InvalidRequest, UpstreamAuthError
from .events import EventBus
from .gateway import Gateway


class GeminiService:
    def __init__(self, settings: Settings, events: EventBus) -> None:
        self.settings = settings
        self.driver = GeminiDriver(settings)
        self.pool = AccountPool(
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

    async def startup(self) -> None:
        await self.pool.load()
        await self.driver.startup()

    async def shutdown(self) -> None:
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
        return True

    async def remove_account(self, acc: Account) -> None:
        async with self._add_lock:  # its port is free for a new account only once closed
            await self.driver.close_window(acc)
            await self.pool.remove(acc.id)

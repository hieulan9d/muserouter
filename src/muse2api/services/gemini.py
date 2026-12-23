"""Gemini web chat: its own accounts and gateway, kept apart from the Muse pool.

The Muse pool drives readiness probes, proxies, renewals and media checks that mean
nothing for a Gemini profile, so a Gemini account never enters it.
"""

from __future__ import annotations

import asyncio

from ..accounts.model import Account
from ..accounts.pool import AccountPool
from ..accounts.store import JsonAccountStore
from ..config import Settings
from ..drivers.gemini.driver import GeminiDriver
from ..errors import InvalidRequest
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
            acquire_timeout=settings.pool_acquire_timeout,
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
            return await self.pool.upsert(acc)

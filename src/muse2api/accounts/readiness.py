"""Periodic no-submit Muse composer readiness, separate from request health."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, field

FRESH_SECONDS = 420


@dataclass
class Readiness:
    state: str = "unknown"
    reason: str | None = None
    checked_at: float | None = None
    next_probe_at: float | None = None
    last_recovered_at: float | None = None
    failures: int = 0
    account: object | None = field(default=None, repr=False)
    scope: str | None = field(default=None, repr=False)
    evidence: dict = field(default_factory=dict)
    checked_monotonic: float | None = None
    next_monotonic: float | None = None

    def public(self):
        return {k:getattr(self,k) for k in (
            "state","reason","checked_at","next_probe_at","last_recovered_at","evidence"
        )}


def account_scope(account) -> str:
    return hashlib.sha256(json.dumps([account.proxy_id, account.cookies, account.cookie_expires],
        sort_keys=True,separators=(",",":")).encode()).hexdigest()


async def run_probes(services):
    pool = services.pool
    while True:
        for account in sorted(pool.all(), key=lambda a: (pool.readiness(a).next_monotonic or 0)):
            if services.events.active_jobs or not account.enabled:
                continue
            async with pool.reserve_probe(account) as reserved:
                if not reserved:
                    continue
                scope=pool.readiness_scope(account)
                evidence={}
                try:
                    async with asyncio.timeout(22):
                        state, reason, evidence = await services.driver.probe_readiness(account.model_copy(deep=True))
                except TimeoutError:
                    state, reason = "unknown", "network"
                except Exception:
                    state, reason = "unknown", "unknown"
                await pool.record_readiness(account,state,reason,scope,evidence)
        await asyncio.sleep(5)

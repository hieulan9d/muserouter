"""Background session keepalive.

muse.ai sessions expire unless refreshed; this loop periodically asks the active
driver to renew each account and merges refreshed cookies back into the pool.
Drivers that do not support renewal simply raise ``FeatureNotImplemented`` and
the loop skips them.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ..drivers.base import MuseDriver
from ..errors import FeatureNotImplemented, UpstreamAuthError, UpstreamProxyError
from .model import AccountStatus
from .pool import AccountPool, note_wake

log = logging.getLogger(__name__)


async def renew_account(pool: AccountPool, driver: MuseDriver, account_id: str, *, automatic: bool = False) -> dict[str, Any]:
    acc = pool.get(account_id)
    if acc is None:
        return {"ok": False, "error": "not found"}
    try:
        info = await driver.renew_session(acc)
    except FeatureNotImplemented as exc:
        return {"ok": False, "error": exc.message}
    except UpstreamProxyError as exc:
        # Says nothing about the session: keep the status, show why.
        acc.last_error = exc.message
        await pool.upsert(acc)
        return {"ok": False, "error": exc.message}
    except UpstreamAuthError as exc:
        acc.status = AccountStatus.INVALID
        acc.last_error = exc.message
        await pool.upsert(acc)
        return {"ok": False, "error": exc.message}

    acc.cookies.update(info.cookies)
    acc.cookie_expires.update(info.cookie_expires)
    acc.meta.update(info.meta)
    acc.meta["renewed_at"] = time.time()
    if info.ok and (not automatic or acc.is_available()):
        acc.last_error = None
        if acc.status == AccountStatus.COOLING:
            acc.status = AccountStatus.ACTIVE
            acc.cooldown_until = 0.0
    note_wake(acc, info.meta)
    await pool.upsert(acc)
    return {"ok": info.ok, "meta": info.meta}


async def keepalive_loop(pool: AccountPool, driver: MuseDriver, interval: float) -> None:
    log.info("keepalive loop started (interval=%ss)", interval)
    while True:
        await asyncio.sleep(interval)
        now = time.time()
        min_age = max(interval, 3600.0)
        usable = [
            acc for acc in pool.all()
            if acc.is_available(now)
        ]
        due = []
        for acc in usable:
            renewed_at = float(acc.meta.get("renewed_at") or 0.0)
            healthy = acc.status == AccountStatus.ACTIVE and not acc.last_error
            if interval >= 60.0 and healthy and renewed_at > now - min_age:
                continue
            due.append(acc)
        for idx, acc in enumerate(due):
            if idx > 0 and interval >= 5.0:
                await asyncio.sleep(min(4.0, interval / 10.0))
            try:
                if not acc.is_available():
                    continue
                result = await renew_account(pool, driver, acc.id, automatic=True)
                log.info("keepalive %s -> %s", acc.id, result.get("ok"))
            except Exception:
                log.exception("keepalive failed for %s", acc.id)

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
from .model import Account, AccountStatus
from .pool import AccountPool, note_wake

log = logging.getLogger(__name__)


async def renew_account(pool: AccountPool, driver: MuseDriver, account_id: str, *, automatic: bool = False) -> dict[str, Any]:
    acc = pool.get(account_id)
    if acc is None:
        return {"ok": False, "error": "not found"}
    if pool.login_pending(account_id):
        return {"ok": False, "error": "login in progress"}
    async with pool.reserve_renewal(acc, automatic=automatic) as allowed:
        if not allowed:
            return {"ok": False, "error": "account busy or disabled"}
        return await _renew_reserved(pool, driver, acc, account_id, automatic)


async def _renew_reserved(pool, driver, acc, account_id, automatic):
    scope = pool.readiness_scope(acc)
    epoch = pool.readiness(acc).epoch
    def stale() -> bool:
        return (pool.login_pending(account_id) or pool.get(account_id) is not acc
                or pool.readiness_scope(acc) != scope or pool.readiness(acc).epoch is not epoch)
    try:
        snapshot = acc.model_copy(deep=True)
        checked = getattr(driver, "renew_session_checked", None)
        info = await checked(snapshot, stale) if callable(checked) else await driver.renew_session(snapshot)
    except FeatureNotImplemented as exc:
        return {"ok": False, "error": exc.message}
    except UpstreamProxyError as exc:
        if stale():
            return {"ok": False, "error": "session changed"}
        # A failed manual refresh cannot replace the cause of an existing cooldown.
        if acc.cooldown_until <= pool.wall_time():
            acc.last_error = exc.message
        await pool.upsert(acc)
        return {"ok": False, "error": exc.message}
    except UpstreamAuthError as exc:
        if stale():
            return {"ok": False, "error": "session changed"}
        acc.status = AccountStatus.INVALID
        acc.last_error = exc.message
        await pool.upsert(acc)
        return {"ok": False, "error": exc.message}

    if stale():
        return {"ok": False, "error": "session changed"}
    acc.cookies.update(info.cookies)
    acc.cookie_expires.update(info.cookie_expires)
    acc.meta.update(info.meta)
    acc.meta["renewed_at"] = time.time()
    if info.ok and not automatic and acc.status == AccountStatus.INVALID and not pool.readiness_enabled:
        acc.status = AccountStatus.COOLING if acc.cooldown_until > pool.wall_time() else AccountStatus.ACTIVE
    # Only a successful explicit retry of an identified proxy failure may
    # retire an unexpired cooldown; a valid session does not prove quota.
    proxy_recovered = (not automatic and acc.status == AccountStatus.COOLING
                       and (acc.last_error or "").startswith("session request through the proxy failed ("))
    if info.ok and (proxy_recovered or acc.cooldown_until <= pool.wall_time()) and (
            not automatic or acc.is_available(pool.wall_time())):
        acc.last_error = None
        if acc.status == AccountStatus.COOLING:
            acc.status = AccountStatus.ACTIVE
            acc.cooldown_until = 0.0
    note_wake(acc, info.meta)
    await pool.upsert(acc)
    return {"ok": info.ok, "meta": info.meta}


def _keeps_session(acc: Account, now: float | None = None) -> bool:
    """A video hold lasts for days: without renewals the session would expire meanwhile,
    and Muse could not even be asked whether the account is back."""
    return acc.is_available(now) or (
        acc.video_hold is not None and acc.enabled and acc.status != AccountStatus.INVALID)


async def keepalive_loop(pool: AccountPool, driver: MuseDriver, interval: float) -> None:
    log.info("keepalive loop started (interval=%ss)", interval)
    while True:
        await asyncio.sleep(interval)
        now = time.time()
        min_age = max(interval, 3600.0)
        usable = [
            acc for acc in pool.all()
            if _keeps_session(acc, now)
        ]
        due = []
        for acc in usable:
            renewed_at = float(acc.meta.get("renewed_at") or 0.0)
            healthy = acc.video_hold is not None or (
                acc.status == AccountStatus.ACTIVE and not acc.last_error)
            if interval >= 60.0 and healthy and renewed_at > now - min_age:
                continue
            due.append(acc)
        for idx, acc in enumerate(due):
            if idx > 0 and interval >= 5.0:
                await asyncio.sleep(min(4.0, interval / 10.0))
            try:
                if not _keeps_session(acc):
                    continue
                result = await renew_account(pool, driver, acc.id, automatic=True)
                log.info("keepalive %s -> %s", acc.id, result.get("ok"))
            except Exception:
                log.exception("keepalive failed for %s", acc.id)

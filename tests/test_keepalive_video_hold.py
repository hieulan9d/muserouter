"""An account hidden for days because of its video quota must stay signed in."""

import asyncio
import contextlib
import time

from muse2api.accounts.keepalive import keepalive_loop
from muse2api.accounts.model import Account, AccountStatus
from muse2api.accounts.pool import AccountPool
from muse2api.accounts.store import JsonAccountStore
from muse2api.drivers.base import SessionInfo


class _Driver:
    def __init__(self):
        self.renewed = []

    async def renew_session(self, account):
        self.renewed.append(account.id)
        return SessionInfo(ok=True, cookies={"s": "new"})


async def test_held_account_is_renewed_and_stays_hidden(tmp_path):
    pool = AccountPool(JsonAccountStore(tmp_path / "accounts.json"))
    now = time.time()
    held = Account(id="held", cookies={"s": "old"})
    held.set_video_hold(source="error", since=now, recover_at=now + 5 * 86400, recover_source="error",
                        next_check_at=now + 5 * 86400, reason="limit")
    cooling = Account(id="cooling", cookies={"s": "old"}, status=AccountStatus.COOLING,
                      cooldown_until=now + 3600)
    await pool.upsert(held)
    await pool.upsert(cooling)
    driver = _Driver()
    task = asyncio.create_task(keepalive_loop(pool, driver, 0.02))
    for _ in range(200):
        await asyncio.sleep(0.01)
        if held.cookies["s"] == "new":
            break
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert set(driver.renewed) == {"held"}
    assert held.video_hold is not None and held.status == AccountStatus.COOLING
    assert not held.is_available()

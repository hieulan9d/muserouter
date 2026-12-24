from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from muse2api.accounts import Account, AccountPool, AccountStatus, JsonAccountStore
from muse2api.drivers.base import ChatRequest, ImageRequest, VideoRequest
from muse2api.drivers.mock import MockDriver
from muse2api.errors import NoAccountAvailable, UpstreamAuthError, UpstreamError
from muse2api.services.gateway import Gateway


async def _pool(tmp_path: Path, n=2, **kw):
    pool = AccountPool(JsonAccountStore(tmp_path / "acc.json"), acquire_timeout=0.2, **kw)
    for i in range(n):
        await pool.upsert(Account(id=f"a{i}", cookies={"hatch_sess": "x"}))
    return pool


async def test_empty_pool_raises(tmp_path: Path):
    pool = await _pool(tmp_path, n=0)
    with pytest.raises(NoAccountAvailable):
        await pool.acquire()


async def test_lru_spreads_load(tmp_path: Path):
    pool = await _pool(tmp_path, strategy="lru")
    first = await pool.acquire()
    await pool.release(first)
    second = await pool.acquire()
    assert first.id != second.id


async def test_concurrency_limit_waits_then_times_out(tmp_path: Path):
    pool = await _pool(tmp_path, n=1)
    held = await pool.acquire()
    with pytest.raises(NoAccountAvailable, match="busy"):
        await pool.acquire()
    waiter = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0.05)
    await pool.release(held)
    assert (await waiter).id == held.id


async def test_auth_error_invalidates(tmp_path: Path):
    pool = await _pool(tmp_path, n=1)
    with pytest.raises(UpstreamAuthError):
        async with pool.lease():
            raise UpstreamAuthError("bad cookie")
    assert pool.get("a0").status == AccountStatus.INVALID  # type: ignore[attr-defined]
    with pytest.raises(NoAccountAvailable):
        await pool.acquire()


async def test_persistence_roundtrip(tmp_path: Path):
    await _pool(tmp_path, n=2)
    reloaded = AccountPool(JsonAccountStore(tmp_path / "acc.json"))
    await reloaded.load()
    assert {a.id for a in reloaded.all()} == {"a0", "a1"}


class _FlakyDriver(MockDriver):
    requires_account = True

    def __init__(self, bad: set[str]):
        super().__init__(delay=0)
        self.bad = bad

    async def chat_stream(self, account, req):
        if account.id in self.bad:
            raise UpstreamError("boom")
        async for d in super().chat_stream(account, req):
            yield d


async def test_gateway_fails_over(tmp_path: Path):
    pool = await _pool(tmp_path, n=2, strategy="round_robin")
    gw = Gateway(pool, _FlakyDriver({"a0"}), max_failover=2)
    text = "".join([d async for d in gw.chat_stream(ChatRequest(prompt="hi", model="m"))])
    assert "hi" in text
    assert pool.get("a0").status == AccountStatus.COOLING  # type: ignore[attr-defined]
    assert pool.get("a1").success_count == 1  # type: ignore[attr-defined]


async def test_single_account_failure_keeps_original_error(tmp_path: Path):
    pool = await _pool(tmp_path, n=1)
    driver = _FlakyDriver({"a0"})
    gw = Gateway(pool, driver, max_failover=2)
    # No other account: no pointless retry that would hide "boom" behind NoAccountAvailable.
    with pytest.raises(UpstreamError, match="boom"):
        _ = [d async for d in gw.chat_stream(ChatRequest(prompt="hi", model="m"))]
    assert pool.get("a0").fail_count == 1  # type: ignore[attr-defined]


async def test_acquire_waits_for_cooldown_to_end(tmp_path: Path):
    pool = await _pool(tmp_path, n=1)
    acc = pool.get("a0")
    acc.status, acc.cooldown_until = AccountStatus.COOLING, time.time() + 0.1  # type: ignore[attr-defined]
    got = await pool.acquire()  # acquire_timeout is 0.2s, cooldown ends after 0.1s
    assert got.id == "a0"


async def test_acquire_fails_fast_when_cooldown_outlasts_timeout(tmp_path: Path):
    pool = await _pool(tmp_path, n=1)
    acc = pool.get("a0")
    acc.status, acc.cooldown_until = AccountStatus.COOLING, time.time() + 60  # type: ignore[attr-defined]
    started = time.monotonic()
    with pytest.raises(NoAccountAvailable, match="cooling"):
        await pool.acquire()
    assert time.monotonic() - started < 0.1


async def test_timeout_temporarily_cools_the_account(tmp_path: Path):
    from muse2api.errors import UpstreamTimeout

    pool = await _pool(tmp_path, n=1)
    with pytest.raises(UpstreamTimeout):
        async with pool.lease():
            raise UpstreamTimeout("video generation timed out")
    acc = pool.get("a0")
    assert acc and acc.status == AccountStatus.COOLING and acc.fail_count == 1
    assert acc.enabled and not acc.is_available() and not pool.has_alternative([])
    acc.cooldown_until = time.time() - 1
    assert (await pool.acquire()).id == "a0"


@pytest.mark.parametrize("kind", ["image", "video"])
async def test_media_switch_and_late_success(tmp_path: Path, kind: str):
    from muse2api.accounts.keepalive import renew_account
    from muse2api.errors import UpstreamTimeout

    pool = await _pool(tmp_path, n=3, cooldown=300)
    seen = []

    class Flaky(MockDriver):
        async def attempt(self, account, req):
            seen.append(account.id)
            if len(seen) < 3:
                raise UpstreamTimeout("offline", code="media_preflight_connection")
            return await getattr(super(), "generate_" + kind)(account, req)

        generate_image = attempt
        generate_video = attempt

    gw = Gateway(pool, Flaky(delay=0))
    if kind == "image":
        assert await gw.generate_image(ImageRequest(prompt="test", model="m"))
    else:
        assert await gw.generate_video(VideoRequest(prompt="test", model="m"))
    assert len(set(seen)) == 3 and pool.stats()["available"] == 1
    assert (await pool.acquire()).id == seen[-1]
    first = pool.get(seen[0])
    assert first
    until = first.cooldown_until
    pool._apply_result(first, None)
    await renew_account(pool, gw.driver, first.id, automatic=True)
    assert not first.is_available() and first.cooldown_until == until
    again = AccountPool(JsonAccountStore(tmp_path / "acc.json"))
    await again.load()
    assert again.stats()["available"] == 1


async def test_busy_image_not_duplicated(tmp_path: Path):
    from muse2api.errors import UpstreamTimeout

    class Busy(MockDriver):
        async def generate_image(self, account, req):
            failure = UpstreamTimeout("generating", code="image_wait_expired")
            failure.retryable = False
            raise failure

    pool = await _pool(tmp_path)
    with pytest.raises(UpstreamTimeout):
        await Gateway(pool, Busy()).generate_image(ImageRequest(prompt="test", model="m"))
    assert pool.stats()["available"] == 1


async def test_other_upstream_errors_still_cool_down(tmp_path: Path):
    pool = await _pool(tmp_path, n=1, cooldown=30)
    with pytest.raises(UpstreamError):
        async with pool.lease():
            raise UpstreamError("browser error")
    assert pool.get("a0").status == AccountStatus.COOLING  # type: ignore[attr-defined]


async def test_priority_prefers_tier_1_and_spills_over_when_busy(tmp_path: Path):
    pool = AccountPool(JsonAccountStore(tmp_path / "acc.json"), strategy="lru", acquire_timeout=0.2)
    await pool.upsert(Account(id="p3", priority=3, cookies={"hatch_sess": "x"}))
    await pool.upsert(Account(id="p1", priority=1, cookies={"hatch_sess": "x"}))
    await pool.upsert(Account(id="p2", priority=2, cookies={"hatch_sess": "x"}))

    # Tier 1 is always chosen first, even after being used (overrides LRU across tiers).
    first = await pool.acquire()
    assert first.id == "p1"
    await pool.release(first)
    again = await pool.acquire()
    assert again.id == "p1"

    # While tier 1 is busy, spill over to tier 2, then tier 3.
    second = await pool.acquire()
    assert second.id == "p2"
    third = await pool.acquire()
    assert third.id == "p3"

    # Releasing tier 1 makes it the top choice again immediately.
    await pool.release(again)
    fourth = await pool.acquire()
    assert fourth.id == "p1"

    for acc in (second, third, fourth):
        await pool.release(acc)


async def test_priority_spreads_within_same_tier_and_falls_back_on_cooldown(tmp_path: Path):
    pool = AccountPool(JsonAccountStore(tmp_path / "acc.json"), strategy="lru", acquire_timeout=0.2)
    await pool.upsert(Account(id="p1a", priority=1, cookies={"hatch_sess": "x"}))
    await pool.upsert(Account(id="p1b", priority=1, cookies={"hatch_sess": "x"}))
    await pool.upsert(Account(id="p2", priority=2, cookies={"hatch_sess": "x"}))

    # Within tier 1, LRU alternates between p1a and p1b without touching p2.
    a = await pool.acquire()
    await pool.release(a)
    b = await pool.acquire()
    assert {a.id, b.id} == {"p1a", "p1b"}

    # With both tier-1 accounts busy, spill over to p2.
    c = await pool.acquire()
    assert {b.id, c.id} == {"p1a", "p1b"}
    d = await pool.acquire()
    assert d.id == "p2"
    for acc in (b, c, d):
        await pool.release(acc)

    # If all tier-1 accounts are cooling, tier-2 is picked immediately.
    for aid in ("p1a", "p1b"):
        acc = pool.get(aid)
        assert acc
        acc.status = AccountStatus.COOLING
        acc.cooldown_until = time.time() + 60
    assert (await pool.acquire()).id == "p2"


async def test_priority_persistence_and_legacy_default(tmp_path: Path):
    path = tmp_path / "acc.json"
    pool = AccountPool(JsonAccountStore(path))
    await pool.upsert(Account(id="hi", priority=1, cookies={"hatch_sess": "x"}))
    await pool.upsert(Account(id="lo", priority=5, cookies={"hatch_sess": "x"}))

    reloaded = AccountPool(JsonAccountStore(path))
    await reloaded.load()
    assert reloaded.get("hi").priority == 1  # type: ignore[union-attr]
    assert reloaded.get("lo").priority == 5  # type: ignore[union-attr]

    # Legacy record without "priority" defaults to 3.
    legacy = Account.model_validate({"id": "old", "cookies": {"hatch_sess": "x"}})
    assert legacy.priority == 3


async def test_weekly_quota_refusal_hides_account_until_reset_then_reopens(tmp_path: Path):
    from muse2api.errors import UpstreamRefused

    pool = AccountPool(JsonAccountStore(tmp_path / "acc.json"), strategy="lru", acquire_timeout=0.2)
    await pool.upsert(Account(id="p1", priority=1, cookies={"hatch_sess": "x"}))
    await pool.upsert(Account(id="p2", priority=2, cookies={"hatch_sess": "x"}))

    reset_at = time.time() + 7200
    with pytest.raises(UpstreamRefused):
        async with pool.lease() as lease:
            assert lease.account.id == "p1"
            raise UpstreamRefused(
                "Tài khoản Muse AI đã đạt giới hạn tuần (Error code: weekly_limit).",
                code="upstream_quota_exhausted",
                provider_code="weekly_limit",
                cooldown_until=reset_at,
            )

    p1 = pool.get("p1")
    assert p1 and p1.status == AccountStatus.COOLING
    assert p1.cooldown_until >= reset_at
    assert not p1.is_available()

    # Next request automatically skips cooled p1 and uses p2.
    nxt = await pool.acquire()
    assert nxt.id == "p2"
    await pool.release(nxt)

    # Once reset time passes, p1 automatically becomes available and takes priority 1 again.
    p1.cooldown_until = time.time() - 1
    reopened = await pool.acquire()
    assert reopened.id == "p1"
    await pool.release(reopened)

"""Read-only health checks: real scheduler/lease/resource code, deterministic clock."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from muse2api.accounts import Account, AccountPool, AccountStatus, JsonAccountStore
from muse2api.accounts.keepalive import renew_account
from muse2api.accounts.readiness import probe_once
from muse2api.errors import Conflict
from muse2api.services.resources import ResourceController


async def make_pool(tmp_path, ids="ABC"):
    time = SimpleNamespace(t=0, epoch=1800000000)
    pool = AccountPool(JsonAccountStore(tmp_path / "demo.json"),
                       monotonic=lambda: time.t, wall_time=lambda: time.epoch + time.t,
                       acquire_timeout=0.1)
    pool.readiness_enabled = True
    for name in ids:
        a = await pool.upsert(Account(id=name, label="Simulation " + name))
        await pool.record_readiness(a, "eligible", None, pool.readiness_scope(a))
    driver = SimpleNamespace(probe_readiness=AsyncMock(return_value=("eligible", None, {})))
    return SimpleNamespace(pool=pool, driver=driver, clock=time, events=SimpleNamespace(active_jobs=True))


async def test_other_video_runs_during_retry_and_b_does_not_dispatch_until_ready(tmp_path):
    svc = await make_pool(tmp_path, "AB")
    p, b = svc.pool, svc.pool.get("B")
    async with p.lease_account("A"):
        await p.record_readiness(b, "unknown", "network", p.readiness_scope(b))
        assert not p._candidates([])[0] and p.readiness(b).next_monotonic == 15
        svc.clock.t = 14.99
        assert await probe_once(svc) is None
        svc.clock.t = 15
        assert await probe_once(svc) == "B"
        assert p.stats()["inflight"] == 1 and p._candidates([])[0] == [b]
        assert p.readiness(b).last_recovered_at == svc.clock.epoch + 15


async def test_backoff_and_wall_clock_jump_cannot_trigger_early_probe(tmp_path):
    svc = await make_pool(tmp_path, "B")
    p, b = svc.pool, svc.pool.get("B")
    await p.request_probe(b)
    svc.driver.probe_readiness.return_value = ("unknown", "provider", {})
    for fail, delay in enumerate((15, 30, 60, 120, 300, 300), 1):
        assert await probe_once(svc) == "B"
        row = p.readiness(b)
        assert row.failures == fail and row.next_monotonic == svc.clock.t + delay
        assert not p._candidates([])[0]
        svc.clock.epoch += 10000
        assert await probe_once(svc) is None
        svc.clock.t += delay
    svc.driver.probe_readiness.return_value = ("eligible", None, {})
    assert await probe_once(svc) == "B"
    assert p.readiness(b).failures == 0
    assert p.readiness(b).next_monotonic == svc.clock.t + 600


@pytest.mark.parametrize("action", ["cancel", "replace", "disable", "pause", "reauth", "aba"])
async def test_single_probe_excludes_named_customer_and_renewal_and_discards_stale_result(tmp_path, action):
    svc = await make_pool(tmp_path)
    p, b, c = svc.pool, svc.pool.get("B"), svc.pool.get("C")
    ready, release = asyncio.Event(), asyncio.Event()

    async def hold(_):
        ready.set()
        await release.wait()
        return "signed_out", "account", {}

    svc.driver.probe_readiness.side_effect = hold
    assert await p.request_probe(b) and not await p.request_probe(b)
    worker = asyncio.create_task(probe_once(svc))
    await asyncio.wait_for(ready.wait(), 1)
    assert not await p.request_probe(b)
    assert await p.request_probe(c)
    assert await probe_once(svc) is None
    assert p._probing == {"B"} and b not in p._candidates([])[0]
    assert not (await renew_account(p, svc.driver, "B"))["ok"]
    with pytest.raises(Conflict):
        async with p.lease_account("B"):
            pytest.fail("reserved probe leaked into named customer route")
    if action == "replace":
        b.cookies = {"mock": "changed"}
        await p.upsert(b)
    elif action in ("disable", "aba"):
        b.enabled = False
        await p.upsert(b)
        if action == "aba":
            b.enabled = True
            await p.upsert(b)
    elif action == "pause":
        assert await p.set_probe_paused(b, True)
        assert await p.set_probe_paused(b, False)
    elif action == "reauth":
        p.login_pending = lambda name: name == "B"
    if action == "cancel":
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker
    else:
        release.set()
        await asyncio.wait_for(worker, 1)
    assert not p._probing and p.readiness(b).state != "signed_out"
    assert svc.driver.probe_readiness.await_count == 1


async def test_renewal_reservation_and_login_block_probe_and_normal_dispatch(tmp_path):
    svc = await make_pool(tmp_path, "AB")
    p, a, b = svc.pool, svc.pool.get("A"), svc.pool.get("B")
    await p.request_probe(a)
    await p.request_probe(b)
    p.login_pending = lambda name: name == "A"
    async with p.reserve_renewal(b) as reserved:
        assert reserved
        assert await probe_once(svc) is None
        assert p.readiness(b).deferred_reason == "renewal"
        assert not p._candidates([])[0]
    assert await probe_once(svc) == "B"
    assert p._candidates([])[0] == [b]


async def test_resource_deferral_no_retry_or_unbounded_extension(tmp_path, monkeypatch):
    svc = await make_pool(tmp_path, "B")
    p, b = svc.pool, svc.pool.get("B")
    ctrl = svc.resources = ResourceController(tmp_path)
    pressure = dict(cpu_percent=10, ram_percent=90, process_mb=10, children_mb=2)
    monkeypatch.setattr(ctrl, "_metrics", lambda: pressure)
    svc.clock.t = 600
    assert await probe_once(svc) is None
    row = p.readiness(b)
    assert row.deferred_reason == "ram" and row.failures == 0 and row.fresh()
    assert row.public()["overdue"] and row.next_monotonic == 600
    svc.clock.t = 660
    assert await probe_once(svc) is None
    assert p._candidates([])[0] == [] and row.public()["state"] == "unknown"
    assert row.public()["reason"] == "expired" and not row.public()["fresh"]
    pressure["ram_percent"] = 10
    ctrl.configure({"mode": "ultra"})
    async with ctrl.slot("image"):
        assert await probe_once(svc) is None and row.deferred_reason == "capacity"
        entered = asyncio.Event()

        async def work():
            async with ctrl.slot("video"):
                entered.set()

        customer = asyncio.create_task(work())
        await asyncio.sleep(0)
        assert await probe_once(svc) is None and row.deferred_reason == "customers"
        assert row.failures == 0
    await asyncio.wait_for(customer, 1)
    assert entered.is_set() and await probe_once(svc) == "B"
    assert not ctrl._probe_active and not p._probing and p.readiness(b).deferred_reason is None


async def test_probe_timeout_does_not_leak_reservations_or_credentials(tmp_path, monkeypatch):
    svc = await make_pool(tmp_path, "A")
    a = svc.pool.get("A")
    await svc.pool.request_probe(a)
    ctrl = svc.resources = ResourceController(tmp_path)
    monkeypatch.setattr(ctrl, "_metrics", lambda: dict(cpu_percent=10, ram_percent=20, process_mb=1, children_mb=0))
    monkeypatch.setattr("muse2api.accounts.readiness.PROBE_TIMEOUT", 0.01)
    clean = asyncio.Event()

    async def stalled(_):
        try:
            await asyncio.Event().wait()
        finally:
            clean.set()

    svc.driver.probe_readiness.side_effect = stalled
    assert await probe_once(svc) == "A" and clean.is_set()
    assert not ctrl._probe_active and not svc.pool._probing
    row = svc.pool.readiness(a)
    assert row.failures == 1 and row.evidence["final_reason"] == "probe_timeout"
    await svc.pool.record_readiness(a, "unknown", "bad-private-text", svc.pool.readiness_scope(a), {
        "target_present": True, "chat": "private-text", "unmet": ["hydration", "private-text"],
        "wait_ms": 12, "final_reason": "private-text", "auth_ui": "private-text",
    })
    assert "private-text" not in str(svc.pool.readiness(a).public())
    assert svc.pool.readiness(a).evidence == {"target_present": True, "unmet": ["hydration"], "wait_ms": 12}


async def test_only_exact_generation_success_extends_health_not_last_probe_or_quota(tmp_path):
    svc = await make_pool(tmp_path, "A")
    p, a = svc.pool, svc.pool.get("A")
    scope = p.readiness_scope(a)
    assert p.issue_success_ticket(a, scope, kind="image") is None
    async with p.lease(kind="image"):
        for kind, verified in [("chat", True), ("image", False)]:
            assert not await p.record_generation_success(a, scope, kind=kind, verified=verified)
        ticket = p.issue_success_ticket(a, scope, kind="image")
        assert ticket
    assert p.readiness(a).next_monotonic == 600
    a.meta["kind_blocked_until"] = {"video": svc.clock.epoch + 2000}
    a.status = AccountStatus.COOLING
    a.cooldown_until = svc.clock.epoch + 2500
    assert await p.record_generation_success(a, scope, kind="image", verified=True, ticket=ticket)
    assert not await p.record_generation_success(a, scope, kind="image", verified=True, ticket=ticket)
    row = p.readiness(a)
    assert row.next_monotonic == 900 and row.checked_monotonic == 0
    for t in (420, 600, 899):
        svc.clock.t = t
        assert row.fresh() and not p.due_probes()
    assert not row.probe_fresh() and p._candidates([])[0] == []
    svc.clock.t = 900
    assert p.due_probes() == [a] and await probe_once(svc) == "A"
    assert a.status == AccountStatus.COOLING and a.cooldown_until == svc.clock.epoch + 2500
    assert a.meta["kind_blocked_until"] == {"video": svc.clock.epoch + 2000}


async def test_late_success_expired_tickets_abandoned_and_cancelled_leases(tmp_path):
    svc = await make_pool(tmp_path, "A")
    p, a = svc.pool, svc.pool.get("A")
    scope = p.readiness_scope(a)
    with pytest.raises(asyncio.CancelledError):
        async with p.lease(kind="video"):
            raise asyncio.CancelledError()
    assert a.success_count == a.fail_count == 0
    async with p.lease(kind="video"):
        ticket = p.issue_success_ticket(a, scope, kind="video")
    svc.clock.t = 121
    assert not await p.record_generation_success(a, scope, kind="video", verified=True, ticket=ticket)
    async with p.lease(kind="video"):
        ticket = p.issue_success_ticket(a, scope, kind="video")
    a.cookies = {"synthetic": "new"}
    await p.upsert(a)
    assert not await p.record_generation_success(a, scope, kind="video", verified=True, ticket=ticket)
    assert not p.readiness(a).fresh()


async def test_new_session_then_unseen_then_failure_then_healthy_with_aging(tmp_path):
    svc = await make_pool(tmp_path)
    p = svc.pool
    svc.clock.t = 585
    b = p.get("B")
    await p.record_readiness(b, "unknown", "network", p.readiness_scope(b))
    svc.clock.t = 600
    await p.upsert(Account(id="D"))
    c = p.get("C")
    c.cookies = {"synthetic": "changed"}
    await p.upsert(c)
    assert [a.id for a in p.due_probes()] == ["C", "D", "B", "A"]
    svc.clock.t = 631
    await p.upsert(Account(id="E"))
    assert p.due_probes()[0].id == "A"


async def test_explicit_admin_renewal_of_disabled_slot_never_counts_as_readiness(tmp_path):
    svc = await make_pool(tmp_path, "A")
    p, a = svc.pool, svc.pool.get("A")
    a.enabled = False
    await p.upsert(a)
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def renew(_):
        entered.set()
        await proceed.wait()
        return SimpleNamespace(ok=True, cookies={"mock": "updated"}, cookie_expires={}, meta={})

    svc.driver.renew_session = AsyncMock(side_effect=renew)
    assert not (await renew_account(p, svc.driver, "A", automatic=True))["ok"]
    svc.driver.renew_session.assert_not_awaited()
    manual = asyncio.create_task(renew_account(p, svc.driver, "A"))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        assert not (await renew_account(p, svc.driver, "A"))["ok"]
        with pytest.raises(Conflict):
            async with p.lease_account("A"):
                pytest.fail("admin test lease overlapped manual renewal")
        assert await probe_once(svc) is None and p._candidates([])[0] == []
        assert not await p.record_generation_success(
            a, p.readiness_scope(a), kind="video", verified=True,
        )
    finally:
        proceed.set()
        result = await asyncio.wait_for(manual, 1)
    assert result["ok"] and a.cookies == {"mock": "updated"}
    assert not a.enabled and not p.readiness(a).fresh() and p.due_probes() == []
    assert p._candidates([])[0] == [] and not p.maintenance_pending("A")
    svc.driver.probe_readiness.assert_not_awaited()


def test_scheduling_requires_admin_and_never_refreshes_or_sends(client, auth, admin, monkeypatch):
    svc = client.app.state.services
    a = client.post("/admin/accounts", headers=admin, json={"cookies": {"dummy": "a"}}).json()["account"]
    url = "/admin/accounts/" + a["id"] + "/probe"
    spies = []
    for name in ("quota", "renew_session", "chat", "video", "image", "probe_readiness"):
        spy = AsyncMock(side_effect=AssertionError(name))
        monkeypatch.setattr(svc.driver, name, spy, raising=False)
        spies.append(spy)
    for path in ("", "/pause", "/resume"):
        assert client.post(url + path).status_code == 401
        assert client.post(url + path, headers=auth).status_code == 401
        assert client.post(url + path, headers=admin).json() == {"ok": True, "changed": True}
        assert client.post(url + path, headers=admin).json() == {"ok": True, "changed": False}
    snapshot = client.get("/admin/accounts", headers=admin).json()
    assert snapshot["probes"]["limit"] == 1 and snapshot["probes"]["active"] == 0
    assert snapshot["data"][0]["readiness"]["manual"]
    for spy in spies:
        spy.assert_not_called()


async def test_stagger_collision_never_extends_evidence_or_delays_retry(tmp_path):
    svc = await make_pool(tmp_path, [str(i) for i in range(100)])
    p = svc.pool
    times = {p.readiness(a).next_monotonic for a in p.all()}
    assert len(times) == 100 and 540 <= min(times) < max(times) == 600
    for a in p.all():
        await p.record_readiness(a, "unknown", "network", p.readiness_scope(a))
    assert {p.readiness(a).next_monotonic for a in p.all()} == {15}


@pytest.mark.parametrize("size", [19, 50])
async def test_opt_in_and_continuous_headroom_no_customer_slot_loss(tmp_path, size):
    svc = await make_pool(tmp_path, [str(i) for i in range(size)])
    p = svc.pool
    opts = dict(adaptive=True, cpu_percent=25, ram_percent=40, customer_waiters=0, free_slots=4)
    svc.clock.t = 600
    assert p.update_probe_limit(**opts) == 1
    svc.clock.t += 15
    assert p.update_probe_limit(**opts) == 1
    assert p.update_probe_limit(**(opts | {"customer_waiters": 1})) == 1
    svc.clock.t += 1
    assert p.update_probe_limit(**opts) == 1
    svc.clock.t += 16
    expected = 1 if size == 19 else 2
    assert p.update_probe_limit(**opts) == expected
    start, release = asyncio.Event(), asyncio.Event()
    ids = set()

    async def hold(a):
        assert a.id not in ids
        ids.add(a.id)
        if len(ids) == expected:
            start.set()
        await release.wait()
        return "eligible", None, {}

    svc.driver.probe_readiness.side_effect = hold
    tasks = [asyncio.create_task(probe_once(svc)) for _ in range(5)]
    try:
        await asyncio.wait_for(start.wait(), 2)
        assert len(p._probing) == expected
        assert p.update_probe_limit(**(opts | {"ram_percent": 95})) == 1
        assert len(p._probing) == expected
        assert await probe_once(svc, resource_reason="ram") is None
    finally:
        release.set()
        await asyncio.gather(*tasks)
    assert not p._probing and len(ids) == expected
    for option in ({"free_slots": 2}, {"cpu_percent": 91}, {"adaptive": False}):
        assert p.update_probe_limit(**(opts | option)) == 1
        assert p.next_probe_scale_at is None


async def test_retained_evidence_and_private_history(tmp_path):
    svc = await make_pool(tmp_path, "A")
    p, a = svc.pool, svc.pool.get("A")
    assert await p.set_probe_paused(a, True)
    assert p.probe_status(a)["video_ready"]
    svc.clock.t = 660
    assert not p.probe_status(a)["video_ready"] and p.probe_status(a)["expired"]
    assert not p.due_probes()
    assert await p.set_probe_paused(a, False)
    for _ in range(20):
        await p.record_readiness(a, "unknown", "opaque test message", p.readiness_scope(a))
    history = p.probe_status(a)["history"]
    assert len(history) == 12 and "opaque test message" not in str(history)


async def test_old_quota_read_cannot_restore_removed_or_replaced_account(tmp_path):
    from muse2api.api.routes.admin import account_quota

    svc = await make_pool(tmp_path, "A")
    p, a = svc.pool, svc.pool.get("A")
    async def delayed(_):
        assert p.maintenance_pending(a.id)
        await p.remove(a.id)
        return {"found": True}
    svc.driver.quota = delayed
    with pytest.raises(Conflict):
        await account_quota(a.id, svc)
    assert not p.get(a.id) and not p.maintenance_pending(a.id)

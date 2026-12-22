from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from muse2api.services import resources
from muse2api.services.resources import QueueFull, ResourceController


@pytest.fixture
def controller(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ResourceController:
    c = ResourceController(tmp_path)
    metrics = dict(cpu_percent=20, ram_percent=55, disk_percent=20, process_mb=100, children_mb=200)
    monkeypatch.setattr(c, "_metrics", lambda: metrics)
    c.configure({"mode": "ultra"})
    return c


def test_real_sample_and_persistence(tmp_path: Path) -> None:
    c = ResourceController(tmp_path / "data")
    snap = c.snapshot()
    assert snap["settings"]["mode"] == "auto"
    assert snap["process_mb"] > 0 and 0 <= snap["disk_percent"] <= 100
    assert c._metrics() is c._metrics()
    config = {"mode": "custom", "max_concurrent": 3, "idle_seconds": 0, "ram_mb": 1024}
    c.configure(config)
    for bad in ({"max_concurrent": 0}, {"ram_mb": True}, {"mode": "bad"}, {"other": 2}):
        with pytest.raises(ValueError):
            c.configure(bad)
    reopened = ResourceController(tmp_path / "data")
    assert reopened.snapshot()["settings"] == config
    assert reopened.effective_idle_seconds == 0


def test_presets_and_pressure(controller: ResourceController) -> None:
    c = controller
    for mode, cap, idle in (("ultra", 1, 15), ("eco", 2, 30), ("balanced", 4, 60), ("high", 8, 180)):
        assert c.configure({"mode": mode})["limit"] == cap
        assert c.effective_idle_seconds == idle
    c._metrics()["ram_percent"] = 75
    assert c.snapshot()["limit"] == 4
    c._metrics()["ram_percent"] = 85
    assert c.snapshot()["pressure"] == "paused"
    c._metrics()["ram_percent"] = 45
    assert c.configure({"ram_mb": 300})["limit"] == 0
    assert c.configure({"ram_mb": 0})["pressure"] == "normal"


async def test_fifo_cancel_and_backpressure(controller: ResourceController, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resources, "_QUEUE_SIZE", 4)
    order = []

    async def work(index: int) -> None:
        async with controller.slot("video"):
            assert controller.snapshot()["active"] == 1
            order.append(index)

    async with controller.slot("chat"):
        jobs = [asyncio.create_task(work(i)) for i in range(4)]
        await asyncio.sleep(0)
        assert controller.snapshot()["waiting"] == 4
        with pytest.raises(QueueFull):
            await work(4)
        for i in (0, 2):
            jobs[i].cancel()
            with pytest.raises(asyncio.CancelledError):
                await jobs[i]
        assert controller.snapshot()["waiting"] == 2
    await asyncio.wait_for(asyncio.gather(jobs[1], jobs[3]), 1)
    assert order == [1, 3]
    assert controller.snapshot()["active"] == controller.snapshot()["waiting"] == 0


async def test_live_resize_and_running_cancellation(controller: ResourceController) -> None:
    entered = asyncio.Event()

    async def work() -> None:
        async with controller.slot("image"):
            entered.set()
            await asyncio.Event().wait()

    async with controller.slot("chat"):
        job = asyncio.create_task(work())
        await asyncio.sleep(0)
        assert not entered.is_set()
        controller.configure({"mode": "eco"})
        await asyncio.wait_for(entered.wait(), 1)
        assert controller.configure({"mode": "ultra"})["active"] == 2
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert controller.snapshot()["active"] == 1


async def test_soft_budget_eventually_allows_one(controller: ResourceController, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resources, "_SAMPLE_SECONDS", 0.01)
    monkeypatch.setattr(resources, "_MAX_PAUSE_SECONDS", 0.02)
    controller.configure({"ram_mb": 1})

    async def work() -> None:
        async with controller.slot("image"):
            assert controller.snapshot()["active"] == 1
            await asyncio.sleep(0.01)

    await asyncio.wait_for(asyncio.gather(work(), work()), 1)

@pytest.mark.parametrize("ram,cpu,peak", [(74,20,10),(75,20,7),(80,20,5),(85,20,3),
                                        (90,20,1),(74,90,5),(75,90,5),(90,90,1)])
async def test_ten_slots_load(controller, ram, cpu, peak):
    c = controller
    c._metrics().update(ram_percent=ram, cpu_percent=cpu)
    c.configure({"mode":"custom", "max_concurrent":10})
    order, counts = [], []
    async def work(i):
        async with c.slot("video"):
            order.append(i)
            counts.append(c.snapshot()["active"])
            await asyncio.sleep(0.005)
    await asyncio.wait_for(asyncio.gather(*(work(i) for i in range(40))), 3)
    assert order == list(range(40))
    assert max(counts) == peak
    assert c.snapshot()["waiting"] == c.snapshot()["active"] == 0


async def test_ten_critical_ram_resume(controller, monkeypatch):
    c = controller
    monkeypatch.setattr(resources, "_MAX_PAUSE_SECONDS", 0)
    monkeypatch.setattr(resources, "_SAMPLE_SECONDS", 0.01)
    c.configure({"mode":"custom", "max_concurrent":10})
    c._metrics()["ram_percent"] = 95
    async def work():
        async with c.slot("image"):
            assert c._metrics()["ram_percent"] < 95
    task = asyncio.create_task(work())
    await asyncio.sleep(0.03)
    assert c.snapshot()["waiting"] == 1
    with c.probe_slot() as reason:
        assert reason == "customers"
    c._metrics()["ram_percent"] = 84
    await asyncio.wait_for(task, 1)


@pytest.mark.parametrize("ram,cpu,peak", [(74, 20, 20), (75, 20, 14), (80, 20, 10), (85, 20, 6),
                                          (90, 20, 2), (74, 90, 10), (75, 90, 10), (90, 90, 2)])
def test_twenty_slots_turbo_scaling(controller: ResourceController, ram: int, cpu: int, peak: int) -> None:
    c = controller
    c._metrics().update(ram_percent=ram, cpu_percent=cpu)
    snap = c.configure({"mode": "turbo"})
    assert snap["settings"]["max_concurrent"] == 20
    assert c.effective_idle_seconds == 20
    assert c.effective_max_concurrent == 20
    assert snap["limit"] == peak

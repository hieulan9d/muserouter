"""SQLite migration, retention and queued jobs."""

import asyncio
import json
import sqlite3
from contextlib import closing

from muse2api.services.resources import ResourceController
from muse2api.services.tasks import Task, TaskManager, TaskStatus


async def test_migration_is_once_and_preserves_valid_rows(tmp_path):
    path = tmp_path / "tasks.json"
    task = Task(kind="image", status=TaskStatus.SUCCEEDED)
    path.write_text(json.dumps([{}, task.model_dump(mode="json")]), encoding="utf-8")
    original = path.read_bytes()
    manager = TaskManager(path)
    await manager.load()
    assert manager.list() == [task]
    assert manager.clear() == 1
    await manager.shutdown()
    assert path.read_bytes() == original
    reopened = TaskManager(path)
    await reopened.load()
    assert reopened.list() == []
    await reopened.shutdown()


async def test_live_job_survives_pruning_and_is_interrupted_on_restart(tmp_path):
    path = tmp_path / "tasks.json"
    manager = TaskManager(path, max_kept=1)
    await manager.load()
    live = manager.start_sync("image", {})
    for _ in range(5):
        job = manager.start_sync("image", {})
        await manager.finish_sync(job, result={"url": "image.png"})
    assert {t.id for t in manager.list()} == {job.id, live.id}
    await manager.shutdown()
    reopened = TaskManager(path, max_kept=1)
    await reopened.load()
    assert {t.id for t in reopened.list()} == {job.id, live.id}
    assert reopened.get(live.id).execution["state"] == "paused_unknown"
    assert reopened.get(live.id).error["code"] == "interrupted"
    await reopened.shutdown()


async def test_idempotency_scoped_to_kind_until_cleared(tmp_path):
    path = tmp_path / "tasks.json"
    manager = TaskManager(path)
    await manager.load()
    calls = []

    async def run(progress):
        calls.append(1)
        return {}

    key = "client-key-must-not-be-persisted"
    task = manager.submit("video", {}, run, idempotency_key=key)
    assert manager.submit("video", {}, run, idempotency_key=key) is task
    assert manager.submit("image", {}, run, idempotency_key=key) is not task
    await asyncio.sleep(0)
    assert len(calls) == 2
    await manager.shutdown()
    with closing(sqlite3.connect(path.with_suffix(".db"))) as db:
        assert key not in "".join(db.iterdump())
    reopened = TaskManager(path)
    await reopened.load()
    assert reopened.submit("video", {}, run, idempotency_key=key).id == task.id
    assert reopened.clear() == 2
    assert reopened.find_by_key("video", key) is None
    await reopened.shutdown()


async def test_cancel_before_start_and_while_waiting(tmp_path, monkeypatch):
    controller = ResourceController(tmp_path)
    monkeypatch.setattr(controller, "_capacity", lambda _: (1, "normal"))
    finished = []

    async def complete(task):
        finished.append(task.id)

    async def run(progress):
        raise AssertionError("must not run")

    manager = TaskManager(tmp_path / "tasks.json", resources=controller, on_finish=complete)
    await manager.load()
    async with controller.slot("image"):
        early = manager.submit("video", {}, run)
        assert await manager.cancel(early.id)
        waiting = manager.submit("video", {}, run)
        await asyncio.sleep(0)
        assert waiting.status == TaskStatus.QUEUED
        assert controller.snapshot()["waiting"] == 1
        assert await manager.cancel(waiting.id)
        await asyncio.sleep(0)
        assert controller.snapshot()["waiting"] == 0
    await manager.shutdown()
    assert early.status == waiting.status == TaskStatus.CANCELLED
    assert finished == [early.id, waiting.id]

"""Cross-process idempotency and restart with real ASGI and a synthetic-only driver."""

from __future__ import annotations

import asyncio
import json
import multiprocessing
import sqlite3
import time
from pathlib import Path

from fastapi.testclient import TestClient

from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.core.models import IMAGE_V2
from muse2api.drivers.mock import MockDriver


def _worker(connection, folder: str, entered, release, calls) -> None:
    class Slow(MockDriver):
        async def generate_image(self, account, req):
            with calls.get_lock():
                calls.value += 1
            entered.set()
            # Do not leave a multiprocessing condition waiter behind when
            # the crash test terminates this fixture process mid-generate.
            # Only the parent releases the fixture. A loaded build machine
            # must not make the clip finish before the peer startup assertion.
            while not Path(release).exists():  # noqa: ASYNC110, ASYNC240
                await asyncio.sleep(.03)
            return await super().generate_image(account, req)

    settings = Settings(_env_file=None, data_dir=Path(folder), api_key="fixture-key",
                        admin_key="fixture-admin", driver="mock")
    app = create_app(settings, Slow(delay=0))
    # Reproduce task ownership, not the Windows machine's background RAM
    # pressure. Keep the real queue; vary scheduling by running real processes.
    app.state.services.resources._metrics = lambda: {
        "cpu_percent": 10.0, "ram_percent": 40.0, "disk_percent": 50.0,
        "process_mb": 64.0, "children_mb": 0.0,
    }
    with TestClient(app) as client:
        connection.send("ready")
        while True:
            command = connection.recv()
            if command is None:
                break
            method, path, payload = command
            result = client.request(method, path, json=payload, headers={
                "Authorization": "Bearer fixture-key", "Idempotency-Key": "same-operation",
            })
            connection.send((result.status_code, result.json()))


def _begin(context, folder, entered, release, calls):
    control, child = context.Pipe()
    worker = context.Process(target=_worker, args=(child, str(folder), entered, release, calls), daemon=True)
    worker.start()
    child.close()
    assert control.poll(30), "fixture Router did not initialize"
    assert control.recv() == "ready"
    return worker, control


def _recv(control):
    assert control.poll(20), "fixture Router did not respond"
    return control.recv()


def _get(control, path):
    control.send(("GET", path, None))
    return _recv(control)


def _stop(worker, control):
    if worker.is_alive():
        control.send(None)
        worker.join(8)
    if worker.is_alive():
        # Only the process created by this fixture, never an installed Router.
        worker.terminate()
        worker.join(5)
    control.close()


def _snapshot(folder, task_id):
    # Diagnostic only for this disposable synthetic database.
    with sqlite3.connect((folder / "tasks.db").as_uri() + "?mode=ro", uri=True) as db:
        raw = db.execute("SELECT body FROM tasks WHERE id=?", (task_id,)).fetchone()
    row = json.loads(raw[0]) if raw else {}
    execution = row.get("execution", {})
    return {"status": row.get("status"), "error": row.get("error"), "phase": execution.get("phase"),
            "writer_lock_exists": (folder / f"tasks.writer-{execution.get('writerId')}.lock").is_file()}


def test_same_operation_from_distinct_running_processes_and_late_join(tmp_path):
    context = multiprocessing.get_context("spawn")
    entered, release, calls = context.Event(), tmp_path / "fixture-release", context.Value("i", 0)
    workers = []
    path = "/v1/images/generations"
    body = {"model": IMAGE_V2, "prompt": "synthetic duck", "async": True}
    try:
        a, left = _begin(context, tmp_path, entered, release, calls)
        workers.append((a, left))
        b, right = _begin(context, tmp_path, entered, release, calls)
        workers.append((b, right))
        for control in (left, right):
            control.send(("POST", path, body))
        ra, rb = _recv(left), _recv(right)
        assert ra[0] == rb[0] == 200
        first = ra[1]["id"]
        assert first == rb[1]["id"]
        assert entered.wait(15) and calls.value == 1
        c, late = _begin(context, tmp_path, entered, release, calls)
        workers.append((c, late))
        code, view = _get(late, path + "/by-key/current")
        assert code == 200 and view["id"] == first
        assert view["status"] == "running" and view["acceptance"] == "unknown", {
            "view": view, "persisted": _snapshot(tmp_path, first), "fixture_processes_alive": [x.is_alive() for x, _ in workers],
        }
        assert view["poll_after_seconds"] == 3
        late.send(("POST", path, {**body, "prompt": "different"}))
        assert _recv(late)[0] == 409
        late.send(("POST", path, body))
        assert _recv(late)[1]["id"] == first
        release.touch()
        for _ in range(100):
            code, view = _get(late, path + "/" + first)
            if code == 200 and view["status"] == "succeeded":
                break
            time.sleep(.03)
        assert view["status"] == "succeeded" and view["acceptance"] == "accepted" and calls.value == 1
    finally:
        release.touch()
        for worker, control in reversed(workers):
            _stop(worker, control)


def test_killed_fixture_writer_stays_unknown_after_restart(tmp_path):
    context = multiprocessing.get_context("spawn")
    entered, release, calls = context.Event(), tmp_path / "fixture-release", context.Value("i", 0)
    workers = []
    path = "/v1/images/generations"
    body = {"model": IMAGE_V2, "prompt": "synthetic lake", "async": True}
    try:
        a, left = _begin(context, tmp_path, entered, release, calls)
        workers.append((a, left))
        left.send(("POST", path, body))
        response = _recv(left)
        assert response[0] == 200 and entered.wait(15)
        first = response[1]["id"]
        a.terminate()
        a.join(5)
        assert a.exitcode is not None and not a.is_alive()
        b, right = _begin(context, tmp_path, entered, release, calls)
        workers.append((b, right))
        status, task = _get(right, path + "/by-key/current")
        assert status == 200 and task["id"] == first and task["acceptance"] == "unknown"
        assert task["execution"]["state"] == "paused_unknown" and task["retryable"] is False
        right.send(("POST", path, body))
        assert _recv(right)[1]["id"] == first and calls.value == 1
    finally:
        release.touch()
        for worker, control in reversed(workers):
            _stop(worker, control)

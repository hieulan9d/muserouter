"""Sync between TaskManager (tasks.db) and RequestLog (requests.db)."""

from __future__ import annotations

import base64
import json
import sqlite3
import time
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from muse2api.config import Settings
from muse2api.errors import UpstreamQuotaError
from muse2api.services.tasks import Task, TaskManager, TaskStatus

_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _wait_task(client: TestClient, admin: dict[str, str], task_id: str) -> dict:
    for _ in range(200):
        tasks = client.get("/admin/tasks", headers=admin).json()["data"]
        task = next(t for t in tasks if t["id"] == task_id)
        if task["status"] not in ("queued", "running"):
            return task
        time.sleep(0.05)
    raise AssertionError(f"task {task_id} did not finish")


def test_sync_image_generation_url_and_b64_tracked_in_tasks_and_requests(
    client: TestClient, auth: dict[str, str], admin: dict[str, str], settings: Settings,
) -> None:
    r_b64 = client.post(
        "/v1/images/generations",
        headers=auth,
        json={"prompt": "a neon cat", "response_format": "b64_json"},
    )
    assert r_b64.status_code == 200, r_b64.text
    b64_body = r_b64.json()
    assert b64_body["data"][0]["b64_json"]
    assert "url" not in b64_body["data"][0]

    r_url = client.post(
        "/v1/images/generations",
        headers=auth,
        json={"prompt": "a blue dog", "response_format": "url"},
    )
    assert r_url.status_code == 200, r_url.text
    assert "/v1/media/img_" in r_url.json()["data"][0]["url"]

    tasks = client.get("/admin/tasks", headers=admin).json()["data"]
    assert len(tasks) == 2
    assert all(t["kind"] == "image" and t["status"] == "succeeded" and t["progress"] == 100 for t in tasks)

    # Store URLs only, never base64 payloads, in the persistent history.
    with closing(sqlite3.connect(settings.tasks_file.with_suffix(".db"))) as db:
        rows = db.execute("SELECT body FROM tasks").fetchall()
    assert len(rows) == 2
    assert all("b64_json" not in body and "/v1/media/img_" in body for body, in rows)
    for t in tasks:
        url = t["result"]["data"][0]["url"]
        assert "/v1/media/img_" in url
        media_path = "/v1/media/" + url.split("/v1/media/", 1)[1]
        assert client.get(media_path).status_code == 200

    reqs = client.get("/admin/requests", headers=admin, params={"hide_polls": "true"}).json()["data"]
    assert len(reqs) == 2
    assert {r["task_id"] for r in reqs} == {t["id"] for t in tasks}
    assert all(r["task_status"] == "succeeded" for r in reqs)
    assert not client.app.state.services.requests._early


def test_sync_image_edit_tracked_in_tasks_and_requests(
    client: TestClient, auth: dict[str, str], admin: dict[str, str],
) -> None:
    r = client.post(
        "/v1/images/edits",
        headers=auth,
        data={"prompt": "add sunglasses", "response_format": "b64_json"},
        files={"image": ("ref.png", _PNG_1X1, "image/png")},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"][0]["b64_json"]

    tasks = client.get("/admin/tasks", headers=admin).json()["data"]
    assert len(tasks) == 1
    task = tasks[0]
    assert task["kind"] == "image"
    assert task["status"] == "succeeded"
    assert task["request"]["references"] == 1
    assert "/v1/media/img_" in task["result"]["data"][0]["url"]

    reqs = client.get("/admin/requests", headers=admin, params={"hide_polls": "true"}).json()["data"]
    assert len(reqs) == 1
    assert reqs[0]["path"] == "/v1/images/edits"
    assert reqs[0]["task_id"] == task["id"]
    assert reqs[0]["task_status"] == "succeeded"


def test_sync_image_generation_failure_recorded_in_tasks_and_requests(
    client: TestClient, auth: dict[str, str], admin: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(account, req):
        raise UpstreamQuotaError("image quota exhausted")

    monkeypatch.setattr(client.app.state.services.driver, "generate_image", refuse)
    r = client.post("/v1/images/generations", headers=auth, json={"prompt": "fail me"})
    assert r.status_code == 429

    tasks = client.get("/admin/tasks", headers=admin).json()["data"]
    assert len(tasks) == 1
    assert tasks[0]["kind"] == "image"
    assert tasks[0]["status"] == "failed"
    assert tasks[0]["error"]["code"] == "upstream_quota_exhausted"

    reqs = client.get("/admin/requests", headers=admin, params={"hide_polls": "true"}).json()["data"]
    assert len(reqs) == 1
    assert reqs[0]["task_id"] == tasks[0]["id"]
    assert reqs[0]["task_status"] == "failed"
    assert not client.app.state.services.requests._early


def test_admin_test_video_logged_in_requests_and_synced_with_tasks(
    client: TestClient, admin: dict[str, str],
) -> None:
    cookies = {"hatch_sess": "a", "hatch_native_auth_device": "b"}
    acc_id = client.post(
        "/admin/accounts", headers=admin, json={"label": "acc1", "cookies": cookies},
    ).json()["account"]["id"]

    res = client.post(f"/admin/accounts/{acc_id}/test-video", headers=admin)
    assert res.status_code == 200, res.text
    task_id = res.json()["task_id"]
    task = _wait_task(client, admin, task_id)
    assert task["status"] == "succeeded"

    reqs = client.get("/admin/requests", headers=admin, params={"hide_polls": "true"}).json()["data"]
    assert len(reqs) == 1
    row = reqs[0]
    assert row["method"] == "POST"
    assert row["path"] == f"/admin/accounts/{acc_id}/test-video"
    assert row["key_id"] == "admin"
    assert row["account_id"] == acc_id
    assert row["task_id"] == task_id
    assert row["task_status"] == "succeeded"
    assert not client.app.state.services.requests._early


@pytest.mark.asyncio
async def test_task_manager_load_persists_interrupted_tasks(tmp_path) -> None:
    path = tmp_path / "tasks.json"
    running = Task(kind="video", status=TaskStatus.RUNNING, request={"prompt": "cut short"})
    path.write_text(json.dumps([running.model_dump(mode="json")]), encoding="utf-8")

    manager = TaskManager(path)
    await manager.load()

    loaded = manager.get(running.id)
    assert loaded is not None
    assert loaded.status == TaskStatus.FAILED
    assert loaded.error is not None and loaded.error["code"] == "interrupted"

    await manager.shutdown()
    assert json.loads(path.read_text(encoding="utf-8")) == [running.model_dump(mode="json")]
    with closing(sqlite3.connect(path.with_suffix(".db"))) as db:
        rows = db.execute("SELECT body FROM tasks").fetchall()
    assert len(rows) == 1
    assert Task.model_validate_json(rows[0][0]) == loaded

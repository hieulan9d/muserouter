"""The per-account "make a 3 second video" test."""

from __future__ import annotations

import time

from muse2api.errors import UpstreamQuotaError

ADMIN = {"Authorization": "Bearer admin-key"}


def _add(client, label):
    cookies = {"hatch_sess": "a", "hatch_native_auth_device": "b"}
    res = client.post("/admin/accounts", headers=ADMIN, json={"label": label, "cookies": cookies})
    assert res.status_code == 200, res.text
    return res.json()["account"]["id"]


def _wait(client, task_id):
    for _ in range(200):
        tasks = client.get("/admin/tasks", headers=ADMIN).json()["data"]
        task = next(t for t in tasks if t["id"] == task_id)
        if task["status"] not in ("queued", "running"):
            return task
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def test_runs_on_the_named_account_even_when_disabled(client):
    _add(client, "first")
    target = _add(client, "second")
    client.patch(f"/admin/accounts/{target}", headers=ADMIN, json={"enabled": False})

    res = client.post(f"/admin/accounts/{target}/test-video", headers=ADMIN)
    assert res.status_code == 200, res.text
    task = _wait(client, res.json()["task_id"])

    assert task["status"] == "succeeded", task
    assert "/v1/media/" in task["result"]["url"]
    assert task["request"]["duration"] == 3
    used = {a["id"]: a["success_count"] for a in client.get("/admin/accounts", headers=ADMIN).json()["data"]}
    assert used[target] == 1
    assert sum(used.values()) == 1


def test_failure_is_reported_and_counts_against_the_account(client, monkeypatch):
    target = _add(client, "only")

    async def refuse(account, req):
        raise UpstreamQuotaError("out of quota")

    monkeypatch.setattr(client.app.state.services.driver, "generate_video", refuse)
    res = client.post(f"/admin/accounts/{target}/test-video", headers=ADMIN)
    task = _wait(client, res.json()["task_id"])

    assert task["status"] == "failed"
    assert task["error"]["code"] == "upstream_quota_exhausted"
    account = client.get("/admin/accounts", headers=ADMIN).json()["data"][0]
    assert account["fail_count"] == 1
    assert account["last_error"] == "out of quota"


def test_unknown_account(client):
    assert client.post("/admin/accounts/nope/test-video", headers=ADMIN).status_code == 404

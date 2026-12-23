import asyncio

from muse2api.errors import UpstreamTimeout
from muse2api.services.tasks import TaskManager, TaskStatus, note_media_phase


async def test_unknown_retained_and_exact_identity_required(tmp_path):
    path = tmp_path / "tasks.json"
    manager = TaskManager(path, max_kept=0)
    await manager.load()
    posts = []

    async def generate(progress):
        posts.append(1)
        note_media_phase(accountId="initial-account", phase="dispatching", remoteRef="verified-opaque-id", principalProof="stable")
        raise UpstreamTimeout("lost provider response", code="media_submission_unknown")

    uncertain = manager.submit("video", {}, generate, idempotency_key="owner-key")
    await asyncio.sleep(0)
    assert uncertain.execution["state"] == "paused_unknown"
    assert uncertain.error["acceptance"] == "unknown"
    await manager.shutdown()

    reopened = TaskManager(path, max_kept=0)
    await reopened.load()
    assert reopened.submit("video", {}, generate, idempotency_key="owner-key").id == uncertain.id
    unmatchable = reopened.start_sync("image", {})
    await reopened.finish_sync(unmatchable, error={"code": "interrupted"})
    calls = []

    async def lookup(account, kind, ref, principal):
        assert principal == "stable"
        calls.append((account, kind, ref))
        return {"accountId": "wrong-account" if len(calls) == 1 else account, "kind": kind,
                "remoteRef": ref, "principalProof": "stable", "status": "completed", "result": {"url": "/v1/media/existing.mp4"}}

    reopened.reconcile = lookup
    await reopened.reconcile_due()
    job = reopened.get(uncertain.id)
    assert job.execution["state"] == "paused_unknown" and job.execution["attempt"] == 1
    await reopened.reconcile_due()
    assert len(calls) == 1  # durable backoff applies
    reopened._note_phase(job, nextAt=0)
    await reopened.reconcile_due()
    assert len(calls) == 2 and calls[0] == ("initial-account", "video", "verified-opaque-id")
    assert job.status == TaskStatus.SUCCEEDED and job.result["url"].endswith("existing.mp4")
    assert posts == [1] and unmatchable.execution["state"] == "paused_unknown"
    await reopened.shutdown()


async def test_missing_remote_proof_stops_after_bounded_attempts(tmp_path):
    manager = TaskManager(tmp_path / "tasks.json")
    await manager.load()
    task = manager.start_sync("image", {})
    manager._note_phase(task, accountId="original", remoteRef="verified", principalProof="stable", phase="dispatching")
    await manager.finish_sync(task, cancelled=True)
    calls = []

    async def lookup(*args):
        calls.append(args)
        return None

    manager.reconcile = lookup
    for _ in range(6):
        manager._note_phase(task, nextAt=0)
        await manager.reconcile_due()
    assert len(calls) == 4 and task.execution["attempt"] == 4
    assert task.execution["state"] == "paused_unknown" and task.error["retryable"] is False
    await manager.shutdown()



async def test_exact_confirmed_failure_only_marks_retry_safe(tmp_path):
    manager = TaskManager(tmp_path / "tasks.json")
    await manager.load()
    posts = []

    async def generate(progress):
        posts.append(1)
        note_media_phase(accountId="account1", remoteRef="positive-proof", principalProof="stable", phase="dispatching")
        raise UpstreamTimeout("uncertain", code="media_submission_unknown")

    task = manager.submit("image", {}, generate, idempotency_key="same")
    await asyncio.sleep(0)

    async def lookup(account, kind, ref, principal):
        assert principal == "stable"
        return dict(accountId=account, kind=kind, remoteRef=ref, principalProof="stable", status="confirmed_not_accepted")

    manager.reconcile = lookup
    await manager.reconcile_due()
    assert task.execution["state"] == "confirmed_failure"
    assert task.error["retryable"] is True and task.error["acceptance"] == "not_accepted"
    assert manager.submit("image", {}, generate, idempotency_key="same") is task
    assert posts == [1]
    await manager.shutdown()



async def test_unclassified_postsend_and_redacted_tombstone_survive_restart(tmp_path):
    path = tmp_path / "tasks.json"
    manager = TaskManager(path, max_kept=0)
    await manager.load()
    calls = []

    async def generate(progress):
        calls.append(1)
        note_media_phase(phase="dispatching", accountId="secret-slot", dispatchAt=123,
                         dispatchPrompt="private text", inputDigests=[])
        raise TypeError("unexpected")

    task = manager.submit("video", {"prompt": "private text"}, generate, idempotency_key="once")
    await asyncio.sleep(0)
    assert task.error["providerCode"] == "internal_error"
    assert task.error["code"] == "media_submission_unknown"
    assert manager.clear() == 0
    await manager.shutdown()
    reopened = TaskManager(path, max_kept=0)
    await reopened.load()
    latest = reopened.submit("video", {}, generate, idempotency_key="once")
    assert latest.id == task.id and calls == [1]
    assert latest.execution == {"state": "paused_unknown", "recovery": "manual_redacted"}
    assert "private text" not in latest.model_dump_json()
    await reopened.shutdown()


def test_sync_image_uses_persisted_phase(client, auth, monkeypatch):
    svc = client.app.state.services

    async def corrupt(req):
        note_media_phase(phase="dispatching", accountId="original")
        raise UpstreamTimeout("unknown fault", code="unexpected")

    monkeypatch.setattr(svc.gateway, "generate_image", corrupt)
    response = client.post("/v1/images/generations", headers=auth, json={"prompt": "mountain"})
    assert not response.is_success
    task = next(t for t in svc.tasks.list() if t.kind == "image")
    assert task.execution["state"] == "paused_unknown"
    assert task.execution["accountId"] == "original"
    assert task.error["providerCode"] == "unexpected"


def test_recovery_requires_typed_router_media_link():
    valid = TaskManager._valid_recovery_result
    assert valid("video", {"url": "/v1/media/normal.mp4"})
    assert not valid("video", {"url": "https://elsewhere.invalid/v1/media/normal.mp4"})
    assert not valid("image", {"data": [{"url": "/v1/media/normal.mp4"}]})
    assert not valid("video", {"url": "/v1/media/../normal.mp4"})

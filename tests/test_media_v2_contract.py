"""Actual ASGI entry points and isolated mock provider. No Muse sessions or generation credits."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import shutil
import sqlite3
import threading
import time
import wave

import pytest
from fastapi.testclient import TestClient

from muse2api.app import create_app
from muse2api.core.models import IMAGE_V2, V2_RATIOS, VIDEO_V2
from muse2api.drivers.base import MediaResult
from muse2api.drivers.mock import MockDriver, _mock_video, _solid_png
from muse2api.errors import Conflict, UpstreamAuthError, UpstreamTimeout
from muse2api.services.tasks import Task, TaskManager, TaskStatus, note_media_phase

IMAGES = "/v1/images/generations"
VIDEOS = "/v1/videos"
EDITS = "/v1/images/edits"
AV = pytest.mark.skipif(not all(shutil.which(tool) for tool in ("ffprobe", "ffmpeg")),
                        reason="FFmpeg tools needed for decoded media assertions")


@pytest.fixture(autouse=True)
def add_default_key(auth):
    auth["Idempotency-Key"] = "v2-test"


@pytest.mark.parametrize("value", [None, "", "not valid", "k" * 201])
def test_v2_requires_a_stable_retry_token(client, auth, value):
    if value is None:
        auth.pop("Idempotency-Key")
    else:
        auth["Idempotency-Key"] = value
    for path, model in ((IMAGES, IMAGE_V2), (VIDEOS, VIDEO_V2)):
        response = client.post(path, headers=auth, json={"model": model, "prompt": "light"})
        assert response.status_code == 400 and response.json()["error"]["code"] == "invalid_idempotency_key"
    assert not client.app.state.services.tasks.list()


def test_unavailable_channel_does_not_download_signed_sources(client, auth, monkeypatch):
    svc = client.app.state.services
    monkeypatch.setattr(svc.driver, "requires_account", True)

    async def never(_):
        pytest.fail("A channel without any grants must not fetch reference URLs")

    monkeypatch.setattr("muse2api.api.media_v2.load_references", never)
    body = {"model": IMAGE_V2, "prompt": "a house",
            "reference_images": ["https://example.invalid/opaque?secret=PRIVATE"]}
    response = client.post(IMAGES, headers=auth, json=body)
    assert response.status_code == 503 and "PRIVATE" not in response.text
    assert not svc.tasks.list()


def test_unreadable_ref_failed_before_admission_and_cannot_overwrite_receipt(client, auth):
    invalid = {"model": IMAGE_V2, "prompt": "a lake", "reference_images": [_data(b"not an image")]}
    rejected = client.post(IMAGES, headers=auth, json=invalid)
    assert rejected.status_code == 400 and rejected.json()["error"]["acceptance"] == "not_created"
    assert client.get(IMAGES + "/by-key/current", headers=auth).status_code == 404
    success = client.post(IMAGES, headers=auth, json={**invalid, "reference_images": [_data(_png(3))]})
    assert success.status_code == 200
    conflicting = client.post(IMAGES, headers=auth, json=invalid)
    assert conflicting.status_code == 409 and "acceptance" not in conflicting.json()["error"]
    assert client.get(IMAGES + "/by-key/current", headers=auth).json()["id"] == success.json()["id"]


def test_quicktime_download_uses_canonical_mime_on_windows(client, monkeypatch):
    monkeypatch.setattr("muse2api.core.media.mimetypes.guess_type", lambda _: ("video/mov", None))
    store = client.app.state.services.media
    artifact = store.save(b"test-mov", "video/quicktime", prefix="vid")
    assert artifact.endswith(".mov")
    response = client.get("/v1/media/" + artifact)
    assert response.content == b"test-mov" and response.headers["Content-Type"] == "video/quicktime"
    result = {"url": "/v1/media/" + artifact}
    assert not TaskManager._valid_recovery_result("video", result)
    assert TaskManager._valid_recovery_result("video", result, v2=True)


def test_overlapping_two_routers_same_api_key_one_driver_call(settings, auth, admin):
    gate = threading.Event()
    started = threading.Event()
    calls = []

    class WaitingMock(MockDriver):
        async def generate_image(self, account, req):
            calls.append(1)
            started.set()
            await asyncio.to_thread(gate.wait, 5)
            return await super().generate_image(account, req)

    body = {"model": IMAGE_V2, "prompt": "ocean", "async": True}
    apps = [create_app(settings, WaitingMock()) for _ in range(2)]
    for app in apps:
        app.state.services.resources._metrics = lambda: {
            "cpu_percent": 10.0, "ram_percent": 40.0, "disk_percent": 50.0,
            "process_mb": 64.0, "children_mb": 0.0,
        }
    with TestClient(apps[0]) as a, TestClient(apps[1]) as b:
        try:
            first = a.post(IMAGES, json=body, headers=auth)
            assert started.wait(2)
            other = b.post(IMAGES, json=body, headers=auth)
            assert other.status_code == 200 and other.json()["id"] == first.json()["id"]
            assert b.post(IMAGES, json={**body, "prompt": "changed"}, headers=auth).status_code == 409
            assert calls == [1]
            assert a.post(IMAGES, json=body, headers=auth).json()["id"] == first.json()["id"]
            tasks = a.get("/admin/tasks", headers=admin).json()["data"]
            assert len(tasks) == 1 and "scope" not in tasks[0]["request"] and "signature" not in tasks[0]["request"]
        finally:
            gate.set()
        assert _done(a, auth, IMAGES, first.json()["id"])["status"] == "succeeded"
    assert calls == [1]


def _data(data, mime="image/png"):
    return "data:" + mime + ";base64," + base64.b64encode(data).decode()


def _png(i):
    return _solid_png(8, 8, (i, 30, 100))


def _audio(extra=0):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0" * (16000 + extra * 1600))
    return buf.getvalue()


def _done(client, auth, path, task_id):
    for _ in range(400):
        response = client.get(path + "/" + task_id, headers=auth)
        assert response.status_code == 200
        body = response.json()
        if body["status"] not in {"queued", "running"}:
            return body
        time.sleep(0.025)
    pytest.fail("Local fixture timed out")


def test_models_report_contract_not_grants(client, auth, monkeypatch):
    def get():
        rows = client.get("/v1/models", headers=auth).json()["data"]
        return {r["id"]: r for r in rows}
    models = get()
    assert models["sora"]["alias_of"] == "muse-video"
    for model in (IMAGE_V2, VIDEO_V2):
        assert models[model]["available"] and models[model]["verification"] == "mock"
        assert models[model]["contract"]["scope"] == "router_ceilings_not_provider_grants"
    monkeypatch.setattr(client.app.state.services.driver, "requires_account", True)
    assert get()[VIDEO_V2]["available"] is False
    for path, model in ((IMAGES, IMAGE_V2), (VIDEOS, VIDEO_V2)):
        result = client.post(path, json={"model": model, "prompt": "waves"}, headers=auth)
        assert result.status_code == 503
        assert result.json()["error"]["acceptance"] == "not_created"
        assert result.json()["error"]["category"] == "model_unverified"
    assert client.app.state.services.tasks.list() == []


def test_openapi_json_and_multipart(client):
    schema = client.get("/openapi.json").json()
    video = schema["components"]["schemas"]["VideoCreateRequest"]["properties"]
    assert {"reference_images", "reference_videos", "reference_audios", "previous_video"} <= set(video)
    assert "multipart/form-data" in schema["paths"][EDITS]["post"]["requestBody"]["content"]


@pytest.mark.parametrize("values", [
    {"duration": 3}, {"duration": 31}, {"seconds": False}, {"seconds": 10.0}, {"seconds": "10"},
    {"duration": 10, "seconds": 11}, {"image": "x", "input_reference": "y"},
    {"model": " Muse-Video-2.0 ", "duration": 10.0}, {"model": "muse-video-v2", "duration": 10},
    {"model": IMAGE_V2}, {"size": "720p"}, {"size": "9:16", "aspect_ratio": "1:1"},
    {"reference_videos": ["x"] * 5, "previous_video": "y"}, {"reference_audios": ["x"] * 6},
    {"reference_images": ["x"] * 11}, {"reference_images": ["x"] * 10, "image": "y"},
    {"reference_images": [{"source": "x", "role": "voice"}]},
    {"reference_images": ["x", {"source": "y", "role": "first_frame"}]},
    {"reference_videos": [{"source": "x", "order": 1}]},
    {"reference_audios": [{"source": "x", "order": 0}], "reference_images": ["x"]},
    {"previous_video": {"source": "x", "role": "style"}},
    {"model": "muse-video", "reference_images": ["x"]},
    {"reference_images": [{"source": "x", "name": "C:/private"}]},
    {"reference_images": [{"source": "x", "SECRET-URL": "not-a-file"}]},
    {"reference_images": ["data:image/jpeg;base64,SECRET-URL"]},
])
def test_v2_invalid_before_admission_and_no_payload_in_errors(client, auth, values):
    r = client.post(VIDEOS, headers=auth, json={"prompt": "waves", "model": VIDEO_V2, **values})
    assert r.status_code == (422 if set(values) <= {"duration", "seconds"} else 400), r.text
    assert "SECRET-URL" not in r.text
    assert not client.app.state.services.tasks.list()


@pytest.mark.parametrize("values", [
    {"n": 2}, {"background": "transparent"}, {"reference_images": [{"role": "first_frame", "source": "x"}]},
    {"reference_videos": ["x"]}, {"reference_audios": ["x"]},
    {"reference_images": [_data(_png(1))] * 2}, {"image": "x", "reference_images": ["y"]},
    {"reference_images": ["x"] * 11}, {"reference_images": [_data(_png(1), "image/jpeg")]},
])
def test_v2_image_rejects_incompatible_media(client, auth, values):
    r = client.post(IMAGES, headers=auth, json={"prompt": "waves", "model": IMAGE_V2, **values})
    assert r.status_code == 400
    assert not client.app.state.services.tasks.list()


@pytest.mark.parametrize("count", [0, 1, 10])
def test_v2_image_exact_references_and_scope(client, auth, admin, count):
    files = [_png(i) for i in range(count)]
    inputs = [{"role": "character", "source": _data(data), "name": f"Linh_{i}", "order": i}
              for i, data in enumerate(files)]
    headers = auth | {"Idempotency-Key": "one-image"}
    body = {"prompt": "Bé mèo", "model": IMAGE_V2, "aspect_ratio": "4:3",
            "reference_images": list(reversed(inputs)), "response_format": "b64_json"}
    result = client.post(IMAGES, headers=headers, json=body)
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["actual_model"] == payload["requested_model"] == IMAGE_V2
    assert payload["verification"] == "mock"
    assert base64.b64decode(payload["data"][0]["b64_json"]).startswith(b"\x89PNG")
    assert [r["sha256"] for r in payload["reference_receipts"]] == [hashlib.sha256(b).hexdigest() for b in files]
    assert all(row["role"] == "character" for row in payload["reference_receipts"])
    assert client.get(IMAGES + "/" + payload["id"], headers=admin).status_code == 404
    assert client.post(IMAGES, headers=headers, json=body).json() == payload
    assert client.post(IMAGES, headers=headers, json=body | {"prompt": "changed"}).status_code == 409
    receipt = client.get(IMAGES + "/by-key/current", headers=headers).json()
    assert receipt["id"] == payload["id"] and receipt["status"] == "succeeded"
    assert len(client.app.state.services.tasks.list()) == 1
    assert "base64" not in client.app.state.services.tasks.list()[0].model_dump_json()


def test_edit_preserves_order_and_legacy_ceiling(client, auth):
    parts = [("image" if i % 2 else "image[]", ("unnamed.png", _png(i), "image/png")) for i in range(6)]
    common = {"prompt": "Bầu trời", "role": ["style"] * 6}
    assert client.post(EDITS, data=common, headers=auth, files=parts).status_code == 400
    r = client.post(EDITS, data=common | {"model": IMAGE_V2}, headers=auth, files=parts)
    assert r.status_code == 200, r.text
    assert [row["sha256"] for row in r.json()["reference_receipts"]] == [
        hashlib.sha256(_png(i)).hexdigest() for i in range(6)
    ]


@pytest.mark.parametrize("index,duration", list(enumerate([4, None, 10, 15, 20, 30])))
@AV
def test_v2_video_real_ffmpeg_fixture_and_duration_boundaries(client, auth, index, duration):
    params = {"seconds": duration} if duration else {}
    body = {"prompt": "waves", "model": VIDEO_V2, "size": V2_RATIOS[index], **params}
    headers = auth | {"Idempotency-Key": "video-proof"}
    response = client.post(VIDEOS, json=body, headers=headers)
    assert response.status_code == 200, response.text
    job = _done(client, auth, VIDEOS, response.json()["id"])
    assert job["status"] == "succeeded", job
    assert job["actual_model"] == job["requested_model"] == VIDEO_V2
    assert job["verification"] == "mock" and job["elapsed_ms"] > 0
    result = job["result"]
    assert result["requested_duration"] == duration
    assert result["duration"] == result["actual_duration"] == (duration if duration is not None else 7)
    assert job["requested_duration"] == duration and job["actual_duration"] == result["duration"]
    assert job["duration_source"] == result["duration_source"] == ("auto" if duration is None else "api")
    assert result["fps"] == 12 and result["audio"] is True
    assert job["output_check"]["sha256"] == hashlib.sha256(client.get(result["url"], headers=auth).content).hexdigest()
    assert client.get(VIDEOS + "/by-key/current", headers=headers).json() == job
    saved = client.app.state.services.tasks.get(job["id"])
    assert saved.request["timeout"] == 600 * max(1, (duration or 30) / 10)


@AV
def test_mixed_v2_video_roles_global_order_and_previous(client, auth):
    body = {
        "model": VIDEO_V2, "prompt": "waves", "duration": 4,
        "input_reference": _data(_png(0)),
        "previous_video": {"source": _data(_mock_video("1:1", 4), "video/mp4"), "order": 0},
        "reference_images": [{"source": _data(_png(1)), "role": "environment", "order": 2}],
        "reference_audios": [{"source": _data(_audio(), "audio/wav"), "role": "voice", "order": 1}],
    }
    r = client.post(VIDEOS, json=body, headers=auth)
    assert r.status_code == 200, r.text
    job = _done(client, auth, VIDEOS, r.json()["id"])
    assert job["status"] == "succeeded", job
    assert [row["role"] for row in job["reference_receipts"]] == [
        "first_frame", "previous_video", "voice", "environment"
    ]
    assert [row["order"] for row in job["reference_receipts"]] == [0, 1, 2, 3]


@AV
def test_v2_mixed_limits_are_per_kind_and_per_channel(client, auth):
    body = {
        "model": VIDEO_V2, "prompt": "forest", "duration": 4,
        "reference_videos": [_data(_mock_video("1:1", i), "video/mp4") for i in range(4, 9)],
        "reference_audios": [_data(_audio(i), "audio/wav") for i in range(5)],
    }
    over = client.post(VIDEOS, json={**body, "image": _data(_png(7))}, headers=auth)
    assert over.status_code == 400 and over.json()["error"]["code"] == "reference_limit"
    assert not client.app.state.services.tasks.list()
    accepted = client.post(VIDEOS, json=body, headers=auth)
    assert accepted.status_code == 200, accepted.text
    job = _done(client, auth, VIDEOS, accepted.json()["id"])
    assert job["status"] == "succeeded"
    assert [r["kind"] for r in job["reference_receipts"]] == ["video"] * 5 + ["audio"] * 5


@AV
def test_short_output_rejected_original_retained_no_replay(settings, auth, monkeypatch):
    driver = MockDriver(delay=0)
    calls = []
    data = _mock_video("1:1", 10)

    async def short(account, req):
        calls.append(req.duration)
        note_media_phase(phase="dispatching")
        return MediaResult(data, "video/mp4", "video", actual_model=req.model)

    monkeypatch.setattr(driver, "generate_video", short)
    headers = auth | {"Idempotency-Key": "short-output"}
    request = {"model": VIDEO_V2, "prompt": "ocean", "seconds": 30}
    with TestClient(create_app(settings, driver)) as c:
        job = _done(c, auth, VIDEOS, c.post(VIDEOS, headers=headers, json=request).json()["id"])
        assert job["status"] == "failed" and job["error"]["code"] == "output_duration_mismatch"
        assert job["error"]["retryable"] is False and job["error"]["acceptance"] == "accepted"
        check = job["output_check"]
        assert check["duration"] == 10 and check["requested_duration"] == 30
        assert c.get("/v1/media/" + check["artifact_id"]).status_code == 404
        assert c.get(f"/v1/jobs/{job['id']}/result?original=true", headers=auth).content == data
    with TestClient(create_app(settings, driver)) as c:
        assert c.post(VIDEOS, headers=headers, json=request).json()["id"] == job["id"]
        c.app.state.services.tasks.clear()
        assert c.post(VIDEOS, headers=headers, json=request).status_code == 409
        assert calls == [30]


@pytest.mark.parametrize("failure", ["wrong_model", "missing_receipt", "unsafe_id", "bad_file"])
def test_mismatched_evidence_never_reports_success(client, auth, monkeypatch, failure):
    svc = client.app.state.services

    async def fake(account, req):
        note_media_phase(phase="dispatching")
        if failure == "unsafe_id":
            note_media_phase(referenceReceipts=[{"id": "https://unsafe/?SECRET", "order": 0, "kind": "image",
                                                  "role": "reference", "sha256": req.references[0].sha256}])
        return [MediaResult(b"broken" if failure == "bad_file" else _png(1), "image/png", "image",
                            actual_model=None if failure == "wrong_model" else IMAGE_V2)]

    monkeypatch.setattr(svc.driver, "generate_image", fake)
    req = {"model": IMAGE_V2, "prompt": "forest", "async": True, "reference_images": [_data(_png(1))]}
    job = _done(client, auth, IMAGES, client.post(IMAGES, json=req, headers=auth).json()["id"])
    assert "SECRET" not in str(job)
    assert job["status"] == "failed" and job["reference_receipts"] == []
    assert job["error"]["code"] == {
        "wrong_model": "output_model_mismatch", "bad_file": "output_invalid"
    }.get(failure, "reference_receipt_mismatch")


def test_postsend_auth_signal_does_not_authorize_replay(client, auth, admin, monkeypatch):
    for i in range(2):
        assert client.post("/admin/accounts", headers=admin,
                           json={"cookies": {"hatch_sess": f"isolated-{i}"}}).status_code == 200
    svc = client.app.state.services
    called = []

    async def disconnected(account, req):
        called.append(account.id)
        note_media_phase(phase="dispatching")
        await asyncio.sleep(0)
        raise UpstreamAuthError("post-send auth")

    monkeypatch.setattr(svc.driver, "generate_video", disconnected)
    body = {"model": VIDEO_V2, "prompt": "ocean", "duration": 30}
    headers = auth | {"Idempotency-Key": "only-once"}
    job = _done(client, auth, VIDEOS, client.post(VIDEOS, json=body, headers=headers).json()["id"])
    assert job["error"]["code"] == "media_submission_unknown"
    assert client.post(VIDEOS, json=body, headers=headers).json()["id"] == job["id"]
    assert len(called) == 1


async def test_two_live_managers_one_sql_reservation(tmp_path):
    path = tmp_path / "tasks.json"
    a, b = TaskManager(path), TaskManager(path)
    await a.load()
    await b.load()  # neither manager caches the other's key
    gate = asyncio.Event()
    calls = []

    async def generate(progress):
        calls.append(1)
        await gate.wait()
        return {}

    args = ("image", {"model": IMAGE_V2}, generate)
    task = a.submit(*args, idempotency_key="identical")
    await asyncio.sleep(0)
    with pytest.raises(Conflict):
        b.submit(*args, idempotency_key="identical")
    assert b.list() == []
    assert calls == [1]
    gate.set()
    await a.wait(task)
    assert a.clear() == 1
    with pytest.raises(Conflict, match="history removed"):
        b.submit(*args, idempotency_key="identical")
    with pytest.raises(Conflict):
        b.guard_legacy_sync("image", "identical")
    assert calls == [1]
    await a.shutdown()
    await b.shutdown()


async def test_additive_guard_preserves_preexisting_duplicate_digests(tmp_path):
    path = tmp_path / "tasks.json"
    old = [Task(kind="video", request={"model": "muse-video"}, status=TaskStatus.SUCCEEDED)
           for _ in range(2)]
    rows = [(t.id, t.model_dump_json(), "historic-duplicate") for t in old]
    db = sqlite3.connect(path.with_suffix(".db"))
    try:
        with db:
            db.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, body TEXT NOT NULL, digest TEXT)")
            db.executemany("INSERT INTO tasks VALUES (?,?,?)", rows)
        manager = TaskManager(path)
        await manager.load()
        await manager.shutdown()
        assert db.execute("SELECT * FROM tasks ORDER BY rowid").fetchall() == rows
    finally:
        db.close()


def test_static_key_rotation_and_changed_artifact(client, auth):
    svc = client.app.state.services
    body = {"prompt": "lake", "model": IMAGE_V2, "response_format": "b64_json"}
    job = client.post(IMAGES, headers=auth, json=body).json()
    path = svc.private_media.path_of(job["output_check"]["artifact_id"])
    path.write_bytes(b"X" * path.stat().st_size)
    assert client.post(IMAGES, headers=auth, json=body).status_code == 404
    svc.settings.api_key = "rotated-test-credential"
    headers = auth | {"Authorization": "Bearer " + svc.settings.api_key}
    assert client.get(IMAGES + "/" + job["id"], headers=headers).status_code == 404
    assert client.get(IMAGES + "/by-key/current", headers=headers).status_code == 404
    assert client.post(IMAGES, headers=headers, json=body).status_code == 409
    assert len(svc.tasks.list()) == 1


@AV
@pytest.mark.parametrize("requested", [4, 30])
@pytest.mark.parametrize("mime", ["video/mp4", "video/quicktime"])
async def test_recovery_requires_scoped_identity_byte_receipt_and_decoded_timeline(settings, requested, mime):
    svc = create_app(settings, MockDriver()).state.services
    manager = svc.tasks
    await manager.load()
    sends = []
    data = _mock_video("1:1", 4)
    if mime == "video/quicktime":
        # Preserve the full MP4 data while changing ftyp major brand to QuickTime.
        # Decoder still verifies actual frames and duration under the MOV demuxer.
        data = data[:8] + b"qt  " + data[12:]
    name = svc.media.save(data, mime, prefix="vid")

    async def generate(progress):
        sends.append(1)
        note_media_phase(accountId="original", remoteRef="job", principalProof="principal",
                         phase="dispatching", referenceReceipts=[])
        raise UpstreamTimeout("Response lost", code="media_submission_unknown")

    task = manager.submit("video", {"model": VIDEO_V2, "duration": requested,
                                    "input_manifest": [], "size": "1:1"}, generate, idempotency_key="key")
    await manager.wait(task)
    await manager.shutdown()
    manager = TaskManager(settings.tasks_file, media=svc.media)
    await manager.load()
    task = manager.get(task.id)
    recovered = {"url": "/v1/media/" + name, "mime": mime, "size": len(data),
                 "sha256": "bad", "actual_model": VIDEO_V2, "extra": "PRIVATE"}

    async def lookup(account, kind, remote, principal):
        return {"accountId": account, "kind": kind, "remoteRef": remote, "principalProof": principal,
                "status": "completed", "result": recovered}

    manager.reconcile = lookup
    await manager.reconcile_due()
    assert task.execution["recovery"] == "pending_artifact_verification"
    recovered["sha256"] = hashlib.sha256(data).hexdigest()
    manager._note_phase(task, nextAt=0)
    await manager.reconcile_due()
    if requested == 4:
        assert task.status == TaskStatus.SUCCEEDED
        assert task.result["duration"] == 4 and task.result["audio"]
    else:
        assert task.status == TaskStatus.FAILED
        assert task.error["code"] == "output_duration_mismatch" and not task.error["retryable"]
    assert "PRIVATE" not in task.model_dump_json()
    assert task.execution["outputCheck"]["artifact_id"] == name
    assert sends == [1]
    await manager.shutdown()


async def test_history_clear_during_lookup_does_not_restore_private_records(tmp_path):
    manager = TaskManager(tmp_path / "tasks.json")
    await manager.load()
    task = manager.start_sync("video", {"model": VIDEO_V2})
    manager._note_phase(task, accountId="account", remoteRef="original", principalProof="proof", phase="dispatching")
    await manager.finish_sync(task, error={"code": "media_submission_unknown"})

    async def lookup(account, kind, remote, principal):
        manager.clear()
        return {"accountId": account, "kind": kind, "remoteRef": remote, "principalProof": principal,
                "status": "confirmed_not_accepted"}

    manager.reconcile = lookup
    await manager.reconcile_due()
    assert task.execution == {"state": "paused_unknown", "recovery": "manual_redacted"}
    assert task.error["retryable"] is False
    await manager.shutdown()

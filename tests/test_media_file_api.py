"""Only local mock API fixtures. No Muse sessions, generation credits or network."""

from __future__ import annotations

import asyncio
import hashlib
import re
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from muse2api.api import middleware
from muse2api.api.routes import jobs
from muse2api.app import create_app
from muse2api.core.models import IMAGE_V2
from muse2api.drivers.base import MediaResult
from muse2api.drivers.mock import MockDriver, _solid_png
from muse2api.services import uploads as storage

IMAGE_PATH = "/v1/images/generations"
PNG = _solid_png(12, 12, (71, 122, 190))


def _put(client, headers, *, kind="image", data=PNG, mime="image/png"):
    return client.post("/v1/files", headers=headers, data={"kind": kind},
                       files={"file": ("private-local-name.png", data, mime)})


def _body(file_id, *, async_=False):
    return {"model": IMAGE_V2, "prompt": "An example still image", "async": async_,
            "reference_images": [{"file_id": file_id, "role": "style", "order": 0}]}


def _refs(auth, suffix="once"):
    return {**auth, "Idempotency-Key": suffix}


def _next_key(client, admin):
    secret = client.post("/admin/keys", json={"name": "secondary-tenant"}, headers=admin).json()["api_key"]
    return {"Authorization": "Bearer " + secret}


def _done(client, auth, task_id):
    for _ in range(150):
        view = client.get(IMAGE_PATH + "/" + task_id, headers=auth).json()
        if view["status"] not in ("queued", "running"):
            return view
        time.sleep(0.015)
    pytest.fail("Mock task did not finish")


def test_metadata_tenant_scope_private_results_and_restart(settings, auth, admin):
    with TestClient(create_app(settings, MockDriver(delay=0))) as client:
        other = _next_key(client, admin)
        response = _put(client, auth)
        assert response.status_code == 201, response.text
        meta = response.json()
        assert re.fullmatch(r"file_[0-9a-f]{32}", meta["id"])
        assert not {"filename", "scope", "data", "path"}.intersection(meta)
        assert meta["size"] == len(PNG) and meta["sha256"] == hashlib.sha256(PNG).hexdigest()
        assert meta["mime"] == "image/png" and meta["object"] == "file"
        assert meta["expires_at"] - meta["created_at"] == 24 * 3600
        file_path = f"/v1/files/{meta['id']}"
        assert client.get(file_path, headers=auth).json() == meta
        unknown = client.get("/v1/files/file_" + "0" * 32, headers=other)
        assert unknown.status_code == 404
        assert client.get(file_path, headers=other).json() == unknown.json()
        assert client.delete(file_path, headers=other).json() == unknown.json()
        assert client.get(file_path).status_code == 401
        trespass = client.post(IMAGE_PATH, headers=_refs(other), json=_body(meta["id"]))
        assert trespass.status_code == 404
        assert not client.app.state.services.tasks.list()

    with TestClient(create_app(settings, MockDriver(delay=0))) as client:
        assert client.get(file_path, headers=auth).json() == meta
        reply = client.post(IMAGE_PATH, headers=_refs(auth), json=_body(meta["id"]))
        assert reply.status_code == 200, reply.text
        task = reply.json()
        path = task["data"][0]["url"]
        proof = task["output_check"]
        assert path == f"/v1/jobs/{task['id']}/result"
        assert proof["download_url"] == path
        assert client.get(path).status_code == 401
        unknown = client.get("/v1/jobs/task_0000/result", headers=other)
        denied = client.get(path, headers=other)
        assert denied.status_code == 404 and denied.json() == unknown.json()
        asset = "/v1/media/" + proof["artifact_id"]
        for headers in ({}, auth, other):
            assert client.get(asset, headers=headers).status_code == 404
        loaded = client.get(path, headers=auth)
        assert loaded.status_code == 200
        assert hashlib.sha256(loaded.content).hexdigest() == proof["sha256"]
        assert loaded.headers["Content-Type"] == "image/png"
        assert loaded.headers["Cache-Control"] == "private, no-store"
        assert loaded.headers["X-Muse-SHA256"] == proof["sha256"]
        assert client.delete(file_path, headers=auth).json() == {
            "id": meta["id"], "object": "file", "deleted": True,
        }
        assert client.get(path, headers=auth).content == loaded.content
        # Exact replay returns its old successful job without accessing the deleted upload.
        assert client.post(IMAGE_PATH, headers=_refs(auth), json=_body(meta["id"])).json()["id"] == task["id"]
        legacy = client.app.state.services.media.save(PNG, "image/png")
        assert client.get("/v1/media/" + legacy).content == PNG


def test_expiry_and_delete_cannot_consume_job_snapshot(settings, auth, monkeypatch):
    ready, continue_ = threading.Event(), threading.Event()
    calls = []
    clock = [int(time.time())]
    monkeypatch.setattr(storage, "_now", lambda: clock[0])

    class WaitingMock(MockDriver):
        async def generate_image(self, account, req):
            calls.append(1)
            ready.set()
            assert await asyncio.to_thread(continue_.wait, 5)
            assert len(req.references) == 1 and req.references[0].data == PNG
            return await super().generate_image(account, req)

    with TestClient(create_app(settings, WaitingMock(delay=0))) as client:
        upload = _put(client, auth).json()
        try:
            r = client.post(IMAGE_PATH, headers=_refs(auth), json=_body(upload["id"], async_=True))
            assert r.status_code == 200, r.text
            assert ready.wait(2)
            clock[0] = upload["expires_at"]
            file_path = "/v1/files/" + upload["id"]
            expected = client.get("/v1/files/file_" + "0" * 32, headers=auth)
            assert client.get(file_path, headers=auth).json() == expected.json()
            assert client.delete(file_path, headers=auth).json() == expected.json()
            assert client.portal.call(client.app.state.services.uploads.prune) == 1
        finally:
            continue_.set()
        assert _done(client, auth, r.json()["id"])["status"] == "succeeded"
        assert calls == [1]


def test_upload_caps_and_content_validation(client, auth, monkeypatch):
    invalid_mime = _put(client, auth, mime="image/jpeg")
    assert invalid_mime.status_code == 400
    assert _put(client, auth, kind="audio").status_code == 400
    assert _put(client, auth, data=b"not a file image").status_code == 400
    monkeypatch.setattr(storage, "MAX_TENANT_FILES", 1)
    assert _put(client, auth).status_code == 201
    limit = _put(client, auth)
    assert limit.status_code == 429 and limit.json()["error"]["code"] == "file_storage_limit"
    monkeypatch.setattr(middleware, "MAX_UPLOAD_BODY_BYTES", 10)
    request = client.post("/v1/files", headers={**auth, "Content-Type": "multipart/form-data; boundary=test"},
                          content=iter([b"--test\r\n", b"Too large body"]))
    assert request.status_code == 413


def test_scope_rotation_and_result_expiry_tamper_fail_closed(client, auth, monkeypatch):
    upload = _put(client, auth).json()
    job = client.post(IMAGE_PATH, json=_body(upload["id"]), headers=_refs(auth)).json()
    result = job["data"][0]["url"]
    proof = job["output_check"]
    path = client.app.state.services.private_media.path_of(proof["artifact_id"])
    original = path.read_bytes()
    monkeypatch.setattr(jobs, "time", SimpleNamespace(time=lambda: proof["expires_at"]))
    assert client.get(result, headers=auth).status_code == 404
    monkeypatch.setattr(jobs, "time", time)
    path.write_bytes(b"x" * len(original))
    assert client.get(result, headers=auth).status_code == 404
    path.write_bytes(original)
    assert client.get(result, headers=auth).content == original
    client.app.state.services.settings.api_key = "dev-rotated-only-fixture"
    rotated = {"Authorization": "Bearer dev-rotated-only-fixture"}
    assert client.get(result, headers=auth).status_code == 401
    assert client.get(result, headers=rotated).status_code == 404
    assert client.get("/v1/files/" + upload["id"], headers=rotated).status_code == 404


def test_private_contract_openapi(client):
    api = client.get("/openapi.json").json()
    upload = api["paths"]["/v1/files"]["post"]
    assert upload["requestBody"]["content"]["multipart/form-data"]["schema"]["required"] == ["kind", "file"]
    assert upload["responses"]["201"]["content"]["application/json"]["schema"]["$ref"].endswith("/FileMetadata")
    result = api["paths"]["/v1/jobs/{task_id}/result"]["get"]["responses"]["200"]
    assert result["content"]["video/mp4"]["schema"] == {"type": "string", "format": "binary"}
    assert "X-Muse-SHA256" in result["headers"] and "Content-Length" in result["headers"]


def test_bad_result_retained_but_never_public(settings, auth):
    bad = b"invalid but retained image"

    class Bad(MockDriver):
        async def generate_image(self, account, req):
            return [MediaResult(bad, "image/png", "image", actual_model=IMAGE_V2)]

    with TestClient(create_app(settings, Bad())) as client:
        initial = client.post(IMAGE_PATH, headers=_refs(auth),
                              json={"model": IMAGE_V2, "prompt": "A still image", "async": True})
        assert initial.status_code == 200, initial.text
        job = _done(client, auth, initial.json()["id"])
        assert job["status"] == "failed"
        check = job["output_check"]
        path = f"/v1/jobs/{job['id']}/result"
        assert client.get(path, headers=auth).status_code == 409
        assert client.get(path + "?original=true").status_code == 401
        assert client.get("/v1/media/" + check["artifact_id"], headers=auth).status_code == 404
        original = client.get(path, params={"original": "true"}, headers=auth)
        assert original.status_code == 200 and original.content == bad
        assert original.headers["Content-Type"] == "application/octet-stream"
        assert original.headers["X-Muse-Artifact-State"] == "retained_original"

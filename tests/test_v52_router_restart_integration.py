"""Offline Router/SQLite -> V52 video recovery across an interrupted worker."""
import asyncio
import json
import threading
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from muse2api.app import create_app
from muse2api.drivers.mock import MockDriver
from muse2api.services.tasks import note_media_phase
from test_v52_media_inputs import media, save, sha  # noqa: F401


def test_router_restart_during_generation_reconciles_before_v52_assembly(
        tmp_path, media, monkeypatch, settings, auth, admin):
    runner, client_driver, image = media
    ids = [f"S{i:02d}" for i in range(1, 8)]
    frames = tmp_path / "02_keyframes"
    frames.mkdir()
    bp = dict(episode_id="ep", shots=[dict(id=i, dur=6, vprompt=i) for i in ids])
    records = []
    for n, sid in enumerate(ids):
        path = frames / f"kf_{sid}.jpg"
        image.new("RGB", (12, 12), (20*n, 0, 0)).save(path)
        records.append(dict(id=sid, status="locked", imageSha256=sha(path)))
    save(tmp_path / "04_qc_reports/scene_qc.json", dict(scenes=records))
    save(tmp_path / "04_qc_reports/gate1_score.json", dict(verdict="PASS", score=98, hard_fails=[]))
    posts, provider, late_checks = [], [], []
    waiting = threading.Event()
    exact = {}

    class Provider(MockDriver):
        async def generate_video(self, account, request):
            provider.append((account.id, request.prompt))
            if request.prompt == "S04":
                exact["accountId"] = account.id
                note_media_phase(accountId=account.id, phase="dispatching",
                                 remoteRef="verified-clip-id", principalProof="principal")
                waiting.set()
                await asyncio.Event().wait()
            return await super().generate_video(account, request)

    mock = Provider(delay=0)

    def wire(method, url, key, body=None, **kw):
        h = dict(auth)
        if kw.get("request_key"):
            h["Idempotency-Key"] = kw["request_key"]
        path = urlsplit(url).path
        if method == "POST":
            posts.append(body["prompt"])
            response = client.post(path, headers=h, json=body)
            response.raise_for_status()
            if body["prompt"] == "S04":
                exact["taskId"] = response.json()["id"]
                assert waiting.wait(5)
                raise TimeoutError("lost accepted response during active generation")
        else:
            response = client.get(path, headers=h)
        response.raise_for_status()
        return response.json()

    def download(url, origin, key, out, **kwargs):
        path = urlsplit(url).path
        if path == "/v1/media/verified-late.mp4":
            Path(out).write_bytes(b"late same-account fixture")
        else:
            response = client.get(path, headers=auth)
            response.raise_for_status()
            Path(out).write_bytes(response.content)

    monkeypatch.setattr(client_driver, "http_json", wire)
    monkeypatch.setattr(client_driver, "download_binary", download)
    monkeypatch.setattr(client_driver, "clip_info", lambda file: dict(duration=6, width=720, height=1280))
    monkeypatch.setattr(runner, "probe_clip", client_driver.clip_info)
    monkeypatch.setattr(client_driver, "time", type("Clock", (), dict(
        time=staticmethod(__import__("time").time), sleep=staticmethod(lambda n: threading.Event().wait(.005)))))
    with TestClient(create_app(settings, mock)) as client:
        client.post("/admin/accounts", headers=admin, json={
            "label": "fixture", "cookies": {"hatch_sess": "test", "hatch_native_auth_device": "test"}
        }).raise_for_status()
        with pytest.raises(RuntimeError, match="S04"):
            runner.run_stage2_shoot_and_whisper(str(tmp_path), bp, max_workers=1)
        assert waiting.is_set() and client.get("/v1/videos/"+exact["taskId"], headers=auth).json()["status"] == "running"
        assert posts == ids

    clips = tmp_path / "03_production/clips_raw"
    unchanged = {i: sha(clips / f"{i}_muse_raw.mp4") for i in ids if i != "S04"}
    with TestClient(create_app(settings, mock)) as client:
        manager = client.app.state.services.tasks
        task = manager.get(exact["taskId"])
        assert task.execution["state"] == "paused_unknown"

        async def reconcile(account, kind, ref, principal):
            late_checks.append((account, kind, ref, principal))
            return dict(accountId="unrelated" if len(late_checks) == 1 else account,
                        kind=kind, remoteRef=ref, principalProof=principal, status="completed",
                        result={"url": "/v1/media/verified-late.mp4"})

        manager.reconcile = reconcile
        client.portal.call(manager.reconcile_due)
        with pytest.raises(RuntimeError, match="S04"):
            runner.run_stage2_shoot_and_whisper(str(tmp_path), bp, max_workers=1)
        with pytest.raises(RuntimeError, match="Stage 2 incomplete"):
            runner.run_stage3_assemble_and_inspect(str(tmp_path), bp, {}, "", "")
        assert not (clips / "S04_muse_raw.mp4").exists()
        manager._note_phase(task, nextAt=0)
        client.portal.call(manager.reconcile_due)
        assert set(runner.run_stage2_shoot_and_whisper(str(tmp_path), bp, max_workers=1)) == set(ids)
        assert posts == ids and len(provider) == 7
        assert late_checks == [(exact["accountId"], "video", "verified-clip-id", "principal")]*2
        assert (clips / "S04_muse_raw.mp4").read_bytes() == b"late same-account fixture"
        assert all(sha(clips / f"{i}_muse_raw.mp4") == digest for i, digest in unchanged.items())


def test_explicit_skip_never_dispatches_or_closes_gate_after_restart(tmp_path, media, monkeypatch):
    runner, driver, image = media
    ids = [f"S{i:02d}" for i in range(1, 8)]
    frames = tmp_path / "02_keyframes"
    frames.mkdir()
    bp = dict(episode_id="ep", shots=[dict(id=i, dur=6, vprompt=i) for i in ids])
    rows = []
    for sid in ids:
        p = frames / f"kf_{sid}.jpg"
        image.new("RGB", (12, 12)).save(p)
        rows.append(dict(id=sid, status="locked", imageSha256=sha(p)))
    save(tmp_path / "04_qc_reports/scene_qc.json", dict(scenes=rows))
    save(tmp_path / "04_qc_reports/gate1_score.json", dict(verdict="PASS", score=98, hard_fails=[]))
    output = tmp_path / "03_production/clips_raw"
    output.mkdir(parents=True)
    prior = output / "S04_muse_raw.mp4"
    prior.write_bytes(b"already-existing-do-not-touch")
    called = []

    def wire(method, endpoint, key, body=None, **kwargs):
        assert method == "POST"
        called.append(body["prompt"])
        return dict(id=body["prompt"], video_url="/output.mp4")

    monkeypatch.setattr(driver, "http_json", wire)
    monkeypatch.setattr(driver, "download_binary", lambda u, o, k, file, **kw: Path(file).write_bytes(b"video"))
    monkeypatch.setattr(driver, "clip_info", lambda f: dict(duration=6, width=720, height=1280))
    monkeypatch.setattr(runner, "probe_clip", driver.clip_info)
    for invalid in ('{"audio":["S01"]}', '{"video":["unknown"]}', '{"image":["S01","S01"]}'):
        monkeypatch.setenv("SWARM_SKIPPED_SHOTS", invalid)
        with pytest.raises(ValueError, match="Invalid skipped"):
            runner.run_stage2_shoot_and_whisper(str(tmp_path), bp, max_workers=1)
    assert not called
    monkeypatch.setenv("SWARM_SKIPPED_SHOTS", '{"video":["S04","S05"]}')
    for _ in range(2):
        with pytest.raises(RuntimeError, match="S04, S05"):
            runner.run_stage2_shoot_and_whisper(str(tmp_path), bp, max_workers=1)
    assert called == ["S01", "S02", "S03", "S06", "S07"]
    assert prior.read_bytes() == b"already-existing-do-not-touch"
    assert not (output / "S05_muse_raw.mp4").exists()
    monkeypatch.delenv("SWARM_SKIPPED_SHOTS")
    with pytest.raises(RuntimeError, match="Stage 2 incomplete"):
        runner.run_stage3_assemble_and_inspect(str(tmp_path), bp, {}, "", "")


def test_image_lineage_recovers_only_same_endpoint_after_lost_acceptance(tmp_path, media, monkeypatch):
    import base64
    import hashlib
    import hmac

    runner, driver, image = media
    ref = tmp_path / "input.jpg"
    image.new("RGB", (16, 16), "red").save(ref)
    calls = []

    def wire(method, url, key, body=None, **kw):
        calls.append((method, url, kw.get("request_key")))
        if method == "POST":
            raise TimeoutError("synthetic lost response")
        if url.endswith("/by-key/current"):
            return {"id": "router-task"}
        return {"id": "router-task", "status": "succeeded", "result": {
            "data": [{"b64_json": base64.b64encode(ref.read_bytes()).decode("ascii")}]}}
    monkeypatch.setattr(driver, "http_json", wire)
    ep = dict(episode_id="épisode", shots=[dict(id="S01", cast_ids=[])])
    with pytest.raises(TimeoutError):
        runner.run_stage1_keyframes(str(tmp_path), ep, str(tmp_path), str(tmp_path), max_workers=1)
    out = tmp_path / "02_keyframes/kf_S01.jpg.references.json"
    assert not out.exists()
    state_file = tmp_path / "02_keyframes/kf_S01.jpg.raw.jpg.request.json"
    pins = json.loads(state_file.read_text(encoding="utf8"))
    assert pins["endpointHash"] == hashlib.sha256(b"https://offline.invalid/v1").hexdigest()
    assert pins["credentialScope"] == hmac.new(b"local-test-key", pins["key"].encode(), hashlib.sha256).hexdigest()
    monkeypatch.setattr(driver, "load_muse_config", lambda: ("https://different.invalid/v1", "local-test-key"))
    with pytest.raises(RuntimeError):
        runner.run_stage1_keyframes(str(tmp_path), ep, str(tmp_path), str(tmp_path), max_workers=1)
    assert len(calls) == 1 and not out.exists()
    monkeypatch.setattr(driver, "load_muse_config", lambda: ("https://offline.invalid/v1", "local-test-key"))
    runner.run_stage1_keyframes(str(tmp_path), ep, str(tmp_path), str(tmp_path), max_workers=1)
    receipt = out.read_text(encoding="utf8")
    expected = hashlib.sha256(json.dumps(["image", *(pins[field] for field in
        ("scene", "key", "credentialScope", "endpointHash"))], ensure_ascii=False,
        separators=(",", ":")).encode("utf8")).hexdigest()
    assert json.loads(receipt)["lineage"] == expected
    assert all(pins[k] not in receipt for k in ("key", "credentialScope", "endpointHash"))
    assert [c[0] for c in calls] == ["POST", "GET", "GET"]


@pytest.mark.parametrize("tail,expected", [
    (b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n', '{"cuts":[]}'),
    (b'data: {"error":{"code":"fail"}}\n\n', None),
    (b'data: [DONE]\n\n', None),
    (b'', None),
])
def test_direct_muse_chat_heartbeat_stream_never_reposts(media, monkeypatch, tail, expected):
    import io

    import requests
    _, driver, _ = media
    prefix = (b': heartbeat\n\n'
              b'data: {"choices":[{"delta":{"content":"{\\"cuts\\":"},"finish_reason":null}]}\n\n'
              b': keepalive\r\n\r\n'
              b'data: {"choices":[{"delta":{"content":"[]}"},"finish_reason":null}]}\n\n')
    calls = []

    class Response:
        status_code = 200
        headers = {"Content-Type": "text/event-stream; charset=utf-8"}
        raw = io.BytesIO(prefix + tail)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.raw.close()

    def post(url, **kwargs):
        calls.append(url)
        assert kwargs["headers"]["X-Muse-SSE-Keepalive"] == "1"
        assert kwargs["stream"] and kwargs["json"]["stream"] is True
        assert kwargs["allow_redirects"] is False
        return Response()

    monkeypatch.setattr(requests, "post", post)
    if expected is None:
        with pytest.raises(RuntimeError):
            driver.muse_chat_text("https://offline.invalid/v1", "test", {"model": "muse-chat"})
    else:
        assert driver.muse_chat_text("https://offline.invalid/v1", "test", {"model": "muse-chat"}) == expected
    assert calls == ["https://offline.invalid/v1/chat/completions"]


def test_direct_chat_explicit_sse_opt_out_one_legacy_request(media, monkeypatch):
    import io

    import requests
    _, driver, _ = media
    monkeypatch.setenv("SWARM_MUSE_CHAT_SSE", "0")
    touched = []
    class Response:
        status_code = 200
        raw = io.BytesIO()
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def iter_content(self, chunk_size):
            yield b'{"choices":[{"message":{"content":"'
            yield b'ok"},"finish_reason":"stop"}]}'
    def post(url, **kwargs):
        touched.append(url)
        assert "X-Muse-SSE-Keepalive" not in kwargs["headers"]
        assert kwargs["headers"]["Accept"] == "application/json"
        assert kwargs["json"]["stream"] is False
        return Response()
    monkeypatch.setattr(requests, "post", post)
    assert driver.muse_chat_text("https://offline.invalid/v1", "test", {"stream": True}) == "ok"
    assert len(touched) == 1

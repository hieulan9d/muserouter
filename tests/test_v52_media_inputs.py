"""V52: exercise real request construction, never a real provider or Studio project."""
import base64
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

SCRIPTS = (Path(__file__).resolve().parents[1] / "studio/swarm_templates"
           / "nam-drama-muse-v52/02_Cong_Cu_Va_Scripts")


def save(file, obj):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(obj), encoding="utf8")


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


@pytest.fixture
def media(tmp_path, monkeypatch):
    image = pytest.importorskip("PIL.Image")
    monkeypatch.setenv("SWARM_QC_RUN_DIR", str(tmp_path))
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=None))
    monkeypatch.setitem(sys.modules, "torch", None)
    runner = None
    for name in ("muse_driver", "safe_zone_9x16", "swarm_episode_runner_template"):
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + ".py"))
        runner = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, runner)
        spec.loader.exec_module(runner)
    driver = sys.modules["muse_driver"]
    monkeypatch.setattr(driver, "load_muse_config", lambda: ("https://offline.invalid/v1", "local-test-key"))
    monkeypatch.setattr(driver, "http_json", lambda *a, **kw: pytest.fail("unexpected network request"))
    monkeypatch.setattr(driver, "download_binary", lambda *a, **kw: pytest.fail("unexpected download"))
    monkeypatch.setattr(runner, "W", 36)
    monkeypatch.setattr(runner, "H", 64)
    return runner, driver, image


def test_real_body_matches_manifest_and_dependency(tmp_path, monkeypatch, media):
    runner, driver, image = media
    cast = tmp_path / ".snapshot/inputs"
    (cast / "locations").mkdir(parents=True)
    profiles = [dict(id=key, name=name, files=[key + ".jpg", key + "-body.jpg"])
                for key, name in (("A", "Alice"), ("B", "Bea"))]
    save(cast / "cast.json", profiles)
    frames = tmp_path / "02_keyframes"
    frames.mkdir()
    ref = frames / "kf_A1.jpg"
    for file, color in [(cast / "A.jpg", "red"), (cast / "B.jpg", "blue"),
                        (cast / "locations/room.jpg", "green"), (ref, "black")]:
        image.new("RGB", (16, 16), color).save(file)
    original = sha(ref)
    save(tmp_path / "04_qc_reports/scene_qc.json",
         dict(scenes=[dict(id="A1", status="locked", imageSha256=original)]))
    shot = dict(id="A2", cast_ids=["A", "B"], location_image="room.jpg", depends_on="A1")
    bp = dict(episode_id="TEST", shots=[dict(id="A1"), shot])
    calls = []

    def transport(method, url, key, body=None, **kw):
        calls.append((method, body))
        if method == "POST":
            return {"id": "owned-task"}
        return {"status": "succeeded", "result": {"data": [{"b64_json": base64.b64encode(ref.read_bytes()).decode()}]}}

    monkeypatch.setattr(driver, "http_json", transport)
    runner.run_stage1_keyframes(str(tmp_path), bp, str(cast), str(tmp_path))
    result = frames / "kf_A2.jpg"
    sidecar = frames / "kf_A2.jpg.references.json"
    data = json.loads(sidecar.read_text(encoding="utf8"))
    assert data["imageSha256"] == sha(result)
    assert data["localQc"]["status"] == "passed" and data["localQc"]["width"] == 36
    refs = data["references"]
    assert [a["id"] for a in refs] == ["A", "B", "location:room.jpg", "scene:A1"]
    assert [a["order"] for a in refs] == [1, 2, 3, 4]
    assert [a["sha256"] for a in refs] == [
        hashlib.sha256(base64.b64decode(uri.split(",")[1])).hexdigest() for uri in calls[0][1]["image"]]
    assert all(sha(tmp_path / a["path"]) == a["sourceSha256"] for a in refs)
    assert "base64" not in str(data) and "local-test-key" not in str(data)
    # A cache hit must neither invent legacy provenance nor spend another request.
    runner.run_stage1_keyframes(str(tmp_path), bp, str(cast), str(tmp_path))
    assert [m for m, b in calls] == ["POST", "GET"]
    assert sha(ref) == original and not (frames / "kf_A1.jpg.references.json").exists()
    image.new("RGB", (16, 16), "white").save(ref)
    with pytest.raises(ValueError, match="stale"):
        runner._plan_references(shot, cast, bp, tmp_path)


@pytest.mark.parametrize("mode", ["missing", "unknown", "overflow", "offscreen", "waiting"])
def test_never_guess_people_or_drop_required_inputs(tmp_path, media, mode):
    runner, _, image = media
    cast = tmp_path / "inputs"
    cast.mkdir()
    image.new("RGB", (16, 16), "red").save(cast / "random.jpg")
    save(cast / "cast.json", [dict(id=k, name=k, files=[k + ".jpg"]) for k in "ABCDE"])
    shot = dict(id="X", cast_ids=["A"])
    bp = dict(episode_id="test", shots=[shot])
    if mode == "offscreen":
        shot["cast_ids"] = []
        assert runner._plan_references(shot, cast, bp, tmp_path) == ([], [])
        return
    if mode == "unknown":
        shot["cast_ids"] = ["Unknown"]
    if mode == "overflow":
        shot["cast_ids"] = list("ABCDE")
    if mode == "waiting":
        bp["shots"].insert(0, dict(id="W"))
        shot.update(cast_ids=[], depends_on=["W"])
        save(tmp_path / "04_qc_reports/scene_qc.json", dict(scenes=[dict(id="W", status="needs_review")]))
        with pytest.raises(ValueError, match="waiting"):
            runner._plan_references(shot, cast, bp, tmp_path)
        return
    with pytest.raises((FileNotFoundError, ValueError)):
        runner.run_stage1_keyframes(str(tmp_path), bp, str(cast), str(tmp_path))


def test_gate1_blocks_all_then_only_one_video_retake(tmp_path, media, monkeypatch):
    runner, driver, image = media
    reports = tmp_path / "04_qc_reports"
    frames = tmp_path / "02_keyframes"
    frames.mkdir()
    shots, records = [], []
    for i, duration in enumerate((1, 6, 10), 1):
        sid = f"S{i:02d}"
        frame = frames / f"kf_{sid}.jpg"
        image.new("RGB", (12, 12), (i * 45, 0, 0)).save(frame)
        shots.append(dict(id=sid, dur=duration, vprompt=sid))
        records.append(dict(id=sid, status="locked", imageSha256=sha(frame)))
    bp = dict(episode_id="ep", shots=shots)
    save(reports / "scene_qc.json", dict(scenes=records))
    gate = reports / "gate1_score.json"
    save(gate, dict(verdict="FAIL"))
    calls = []

    def submit(method, url, key, body, **kwargs):
        assert method == "POST" and url.endswith("/videos")
        assert kwargs["request_key"]
        calls.append((body["prompt"], body["duration"], kwargs["request_key"]))
        return dict(id="task-" + body["prompt"].splitlines()[0], video_url="/fake.mp4")

    monkeypatch.setattr(driver, "http_json", submit)
    monkeypatch.setattr(driver, "download_binary", lambda url, origin, key, out, **kw: Path(out).write_bytes(b"fake-video"))
    monkeypatch.setattr(driver, "clip_info", lambda f: dict(duration=4, width=720, height=1280))
    monkeypatch.setattr(runner, "probe_clip", driver.clip_info)
    with pytest.raises(ValueError, match="Gate 1"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    save(gate, dict(verdict="PASS", score=95, hard_fails=[]))
    last = frames / "kf_S03.jpg"
    valid = last.read_bytes()
    last.write_bytes(b"stale")
    with pytest.raises(ValueError, match="stale"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    assert not calls
    last.write_bytes(valid)
    records[-1]["references"] = [{"path": "superseded.jpg", "sourceSha256": "0" * 64}]
    save(reports / "scene_qc.json", dict(scenes=records))
    with pytest.raises(ValueError, match="S03: changed reference"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    assert not calls
    del records[-1]["references"]
    save(reports / "scene_qc.json", dict(scenes=records))
    runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    assert sorted((i, dur) for i, dur, key in calls) == [("S01", 1), ("S02", 6), ("S03", 10)]
    # Exercise the actual Studio retake archive operation when dependencies exist.
    clips = tmp_path / "03_production/clips_raw"
    archive = tmp_path / "versions/S02/v1"
    server = SCRIPTS.parents[2] / "infinite_canvas/packages/server"
    if shutil.which("node") and (server / "node_modules/tsx").is_dir():
        save(tmp_path / "run.json", {})
        save(tmp_path / "01_blueprint/episode_blueprint.json", bp)
        script = """
        import {chooseScene} from './src/server/swarm-scenes.ts';
        await chooseScene(process.argv[1], {commandId:'00000000-0000-4000-8000-000000000001',
          revision:1, action:'retake',scene:'S02'});
        """
        subprocess.run(["node", "--import", "tsx", "--input-type=module", "-e", script, str(tmp_path)],
                       cwd=server, timeout=30, check=True)
    else:
        archive.mkdir(parents=True)
        for suffix in ("", ".scene.json", ".whisper.json"):
            (clips / ("S02_muse_raw.mp4" + suffix)).rename(archive / ("clip.mp4" + suffix))
    assert (archive / "clip.mp4").read_bytes() == b"fake-video"
    monkeypatch.setenv("SWARM_RETAKE_SHOTS", '["missing"]')
    with pytest.raises(ValueError, match="Invalid or unapproved"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    monkeypatch.setenv("SWARM_RETAKE_SHOTS", '["S02"]')
    preserved = clips / "S03_muse_raw.mp4"
    preserved.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="stale unaffected clip"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    assert len(calls) == 3
    preserved.write_bytes(b"fake-video")
    monkeypatch.setenv("SWARM_RETAKE_NOTES", '{"S03":"wrong scope"}')
    with pytest.raises(ValueError, match="unselected"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    monkeypatch.setenv("SWARM_RETAKE_NOTES", '{"S02":"preserve eyeline"}')
    runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    assert len(calls) == 4 and calls[-1][0] == "S02\nValidated repair (preserve other approved details): preserve eyeline"
    runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    assert len(calls) == 4
    monkeypatch.setenv("SWARM_RETAKE_NOTES", '{"S02":"different repair"}')
    with pytest.raises(RuntimeError, match="S02"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    assert len(calls) == 4
    assert len(set(c[2] for c in calls)) == 4
    assert json.loads((clips / "S02_muse_raw.mp4.scene.json").read_text(encoding="utf8"))["imageSha256"] == records[1]["imageSha256"]


@pytest.mark.parametrize("outcome", ["failed", "error"])
def test_terminal_task_resume_cannot_create_new_job_in_same_stage(tmp_path, media, monkeypatch, outcome):
    _, driver, _ = media
    monkeypatch.setenv("SWARM_REPAIR_RECEIPT", "1")
    posts = []

    def transport(method, url, key, body=None, **kw):
        if method == "POST":
            posts.append(kw["request_key"])
            return {"id": "task1"}
        return {"status": outcome}

    monkeypatch.setattr(driver, "http_json", transport)
    raw = str(tmp_path / "kf_S01.jpg.raw.jpg")
    with pytest.raises(RuntimeError, match=outcome):
        driver.muse_gen_keyframe("ep_S01", "repair", [], raw)
    with pytest.raises(RuntimeError, match="terminal Router failure"):
        driver.muse_gen_keyframe("ep_S01", "repair", [], raw)
    assert len(posts) == 1
    other = tmp_path / "explicit-new-version"
    other.mkdir()
    with pytest.raises(RuntimeError, match=outcome):
        driver.muse_gen_keyframe("ep_S01", "repair", [], str(other / Path(raw).name))
    assert len(set(posts)) == 2


@pytest.mark.parametrize("kind", ["image", "video"])
@pytest.mark.parametrize("result", ["cancelled", "canceled", "interrupted", "media_submission_unknown"])
def test_ambiguous_submission_retains_receipt_no_new_post(tmp_path, media, monkeypatch, kind, result):
    _, driver, image = media
    ref = tmp_path / "sample.jpg"
    image.new("RGB", (16, 16)).save(ref)
    requests = []

    def transport(method, url, key, body=None, **kw):
        requests.append(method)
        if method == "POST":
            return {"id": "server-task"}
        return {"status": result if result.startswith("cancel") else "failed", "error": {"code": result}}

    monkeypatch.setattr(driver, "http_json", transport)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            if kind == "video":
                driver.muse_gen_video("S1", "clip", str(ref), 3, str(tmp_path / "part.mp4"))
            else:
                driver.muse_gen_keyframe("S1", "frame", [], str(tmp_path / "raw.jpg"))
    assert requests == ["POST", "GET"]
    saved = next(tmp_path.glob("*.json"))
    state = json.loads(saved.read_text(encoding="utf8"))
    assert state["status"] == "submission_unknown"
    assert state["taskId"] == "server-task"


@pytest.mark.parametrize("kind", ["image", "video"])
def test_lost_post_credential_change_and_eviction_never_resubmit(tmp_path, media, monkeypatch, kind):
    _, driver, image = media
    ref = tmp_path / "sample.jpg"
    image.new("RGB", (16, 16)).save(ref)
    requests = []

    def transport(method, url, key, body=None, **kw):
        requests.append((method, kw.get("request_key")))
        if method == "POST":
            raise TimeoutError("lost response")
        assert url.endswith("/by-key/current")
        raise driver.urllib.error.HTTPError(url, 404, "missing or evicted", {}, None)

    def submit():
        if kind == "video":
            driver.muse_gen_video("S1", "clip", str(ref), 3, str(tmp_path / "part.mp4"))
        else:
            driver.muse_gen_keyframe("S1", "frame", [], str(tmp_path / "raw.jpg"))

    monkeypatch.setattr(driver, "http_json", transport)
    with pytest.raises(TimeoutError):
        submit()
    monkeypatch.setattr(driver, "load_muse_config", lambda: ("https://offline.invalid/v1", "other-key"))
    with pytest.raises(RuntimeError):
        submit()
    assert len(requests) == 1
    monkeypatch.setattr(driver, "load_muse_config", lambda: ("https://offline.invalid/v1", "local-test-key"))
    for _ in range(2):
        with pytest.raises(RuntimeError, match="cannot reconcile"):
            submit()
    assert [x[0] for x in requests] == ["POST", "GET", "GET"]
    assert len({x[1] for x in requests}) == 1


def test_master_scene_exact_bytes_and_prompt(tmp_path, media, monkeypatch):
    runner, driver, image = media
    master = tmp_path / "approved.jpg"
    image.new("RGB", (20, 20), "green").save(master)
    shot = dict(id="S1", cast_ids=[], kf_prompt="base", continuity_prompt="fixed camera",
                location_image="unapproved.jpg", continuity_replace_location=True,
                continuity_refs=[dict(id="master", path=master.name, sha256=sha(master))])
    bp = dict(episode_id="dst", shots=[shot])
    calls = []

    def transport(method, url, key, body=None, **kwargs):
        calls.append(body)
        raise TimeoutError

    monkeypatch.setattr(driver, "http_json", transport)
    shot["continuity_wait"] = ["pending"]
    with pytest.raises(ValueError, match="waiting"):
        runner.run_stage1_keyframes(str(tmp_path), bp, str(tmp_path), str(tmp_path))
    shot["continuity_wait"] = []
    with pytest.raises(TimeoutError):
        runner.run_stage1_keyframes(str(tmp_path), bp, str(tmp_path), str(tmp_path))
    assert len(calls) == 1 and calls[0]["image"] == [driver.to_durl(master)]
    assert "fixed camera" in calls[0]["prompt"]
    image.new("RGB", (20, 20), "blue").save(master)
    with pytest.raises(ValueError, match="stale approved"):
        runner.run_stage1_keyframes(str(tmp_path), bp, str(tmp_path), str(tmp_path))
    assert len(calls) == 1


def test_gate2_contact_sheet_real_ffmpeg(tmp_path, media):
    runner, _, image = media
    binary = SCRIPTS.parents[3] / "bin/ffmpeg.exe"
    executable = str(binary) if binary.is_file() else shutil.which("ffmpeg")
    if not executable:
        pytest.skip("requires FFmpeg")
    clip = tmp_path / "S05_muse_raw.mp4"
    subprocess.run([executable, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=120x200:rate=12:duration=1", "-an", "-c:v", "mpeg4", str(clip)],
                   check=True, timeout=25)
    sheet = runner.clip_frame_sheet(executable, str(tmp_path), [{"id": "S05"}], str(tmp_path))
    with image.open(sheet) as picture:
        assert picture.size == (216 * 4, 410)
        assert picture.crop((0, 26, 216, 410)).tobytes() != picture.crop((432, 26, 648, 410)).tobytes()


@pytest.mark.parametrize("kind", ["image", "video"])
def test_resume_after_account_failover_lost_response_and_router_restart(
        tmp_path, media, monkeypatch, settings, auth, admin, kind):
    """In-process FastAPI + SQLite + mock driver: no external Muse account."""
    import time
    from urllib.parse import urlsplit

    from fastapi.testclient import TestClient

    from muse2api.app import create_app
    from muse2api.drivers.mock import MockDriver
    from muse2api.errors import UpstreamTimeout

    _, driver, image = media
    ref = tmp_path / "portrait.jpg"
    image.new("RGB", (24, 24), "red").save(ref)
    output = tmp_path / ("kf_A.jpg" if kind == "image" else "A.mp4")
    submissions, attempts, received, lookups = [], [], [], []
    route = "/v1/images/generations" if kind == "image" else "/v1/videos"
    lookup = route + "/by-key/current"
    mock = MockDriver(delay=0)
    original = getattr(mock, "generate_" + kind)

    async def flaky(account, req):
        attempts.append(account.id)
        if len(attempts) == 1:
            raise UpstreamTimeout("offline preflight failure", code="media_preflight_connection")
        attachments = req.reference_images if kind == "image" else [req.first_frame]
        received.append([hashlib.sha256(item.data).hexdigest() for item in attachments])
        return await original(account, req)

    def transport(method, url, key, body=None, **kw):
        path = urlsplit(url).path
        headers = dict(auth)
        if kw.get("request_key"):
            headers["Idempotency-Key"] = kw["request_key"]
        if method == "POST":
            assert not submissions
            response = client.post(path, headers=headers, json=body)
            assert response.is_success, response.text
            submissions.append((response.json()["id"], headers["Idempotency-Key"]))
            raise TimeoutError("client lost the already accepted Router response")
        if path == lookup:
            lookups.append(headers["Idempotency-Key"])
        response = client.get(path, headers=headers)
        if response.status_code == 404:
            raise driver.urllib.error.HTTPError(url, 404, "not found", {}, None)
        assert response.is_success, response.text
        return response.json()

    def download(url, origin, key, out, **kwargs):
        response = client.get(urlsplit(url).path, headers=auth)
        assert response.is_success
        Path(out).write_bytes(response.content)

    def invoke():
        if kind == "image":
            driver.muse_gen_keyframe("A", "portrait", [ref], str(output))
        else:
            driver.muse_gen_video("A", "waves", str(ref), 5, str(output))

    monkeypatch.setattr(mock, "generate_" + kind, flaky)
    monkeypatch.setattr(driver, "http_json", transport)
    monkeypatch.setattr(driver, "download_binary", download)
    monkeypatch.setattr(driver, "clip_info", lambda f: dict(duration=5, width=128, height=128))
    with TestClient(create_app(settings, mock)) as client:
        for i in range(2):
            response = client.post("/admin/accounts", headers=admin, json={
                "label": str(i), "cookies": {"hatch_sess": f"test-{i}", "hatch_native_auth_device": "test"}})
            assert response.is_success
        with pytest.raises(TimeoutError):
            invoke()
        tid, key = submissions[0]
        for _ in range(120):
            job = client.get(route + "/" + tid, headers=auth).json()
            if job["status"] not in ("running", "queued"):
                break
            time.sleep(.02)
        assert job["status"] == "succeeded", job.get("error")
        assert len(attempts) == len(set(attempts)) == 2
        assert len(received) == 1
        if kind == "image":
            intent = json.loads(Path(str(output) + ".request.json").read_text(encoding="utf8"))
            assert received[0] == [a["sha256"] for a in intent["references"]]
        assert client.get(lookup, headers={"Idempotency-Key": key}).status_code == 401
        denied = client.get(lookup, headers={**admin, "Idempotency-Key": key})
        assert denied.status_code == 404 and tid not in denied.text
        assert client.get(lookup, headers=auth).status_code == 404
        assert client.get(lookup, headers={**auth, "Idempotency-Key": "other"}).json() == denied.json()

    with TestClient(create_app(settings, mock)) as client:
        invoke()
        assert output.is_file() and output.stat().st_size
        assert lookups == [key] and len(submissions) == len(received) == 1
        assert client.get(lookup, headers={**auth, "Idempotency-Key": key}).json()["id"] == tid
        # Simulate task metadata being evicted; a lookup must not submit new work.
        svc = client.app.state.services
        assert svc.tasks.clear() == 1
        assert client.get(lookup, headers={**auth, "Idempotency-Key": key}).status_code == 404
        assert not svc.tasks.list()
        assert len(received) == 1


def test_manifest_late_mutation_cannot_publish_or_repost(tmp_path, media, monkeypatch, capsys):
    runner, driver, image = media
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    save(inputs / "cast.json", [dict(id="A", name="Alice", files=["A.jpg"])])
    frame = inputs / "A.jpg"
    image.new("RGB", (16, 16), "red").save(frame)
    data = base64.b64encode(frame.read_bytes()).decode()
    bp = dict(episode_id="ep", shots=[dict(id="A1", cast_ids=["A"])])
    calls = []

    def transport(method, url, key, body=None, **kw):
        calls.append(method)
        if method == "POST":
            return {"id": "accepted"}
        image.new("RGB", (16, 16), "blue").save(frame)
        return {"status": "succeeded", "result": {"data": [{"b64_json": data}]}}

    monkeypatch.setattr(driver, "http_json", transport)
    with pytest.raises(ValueError, match="stale reference"):
        runner.run_stage1_keyframes(str(tmp_path), bp, str(inputs), str(tmp_path))
    assert not (tmp_path / "02_keyframes/kf_A1.jpg").exists()
    event = json.loads(capsys.readouterr().out.strip())
    assert event["event"] == "frame_local_qc" and event["status"] == "needs_review"
    with pytest.raises(RuntimeError):
        runner.run_stage1_keyframes(str(tmp_path), bp, str(inputs), str(tmp_path))
    assert calls == ["POST", "GET"]


def test_overflow_cast_sheet_keeps_master_prop_and_every_actor(tmp_path, media, monkeypatch):
    runner, driver, image = media
    cast = tmp_path / "inputs"
    cast.mkdir()
    ids = ["A", "B", "C", "D"]
    for i, name in enumerate(ids + ["master", "prop"]):
        image.new("RGB", (24, 32), (i * 40, 10, 80)).save(cast / (name + ".jpg"))
    save(cast / "cast.json", [dict(id=i, name=i, files=[i + ".jpg"]) for i in ids])
    refs = [dict(id=k, path=f"inputs/{k}.jpg", sha256=sha(cast / (k + ".jpg"))) for k in ("master", "prop")]
    shot = dict(id="S1", cast_ids=ids, continuity_refs=refs, continuity_cast_sheet=True)
    bp = dict(episode_id="test", shots=[shot])
    sent = []
    payload = base64.b64encode((cast / "master.jpg").read_bytes()).decode()

    def transport(method, url, key, body=None, **kwargs):
        if method == "POST":
            sent.append(body)
            return {"id": "task"}
        return {"status": "succeeded", "result": {"data": [{"b64_json": payload}]}}

    monkeypatch.setattr(driver, "http_json", transport)
    runner.run_stage1_keyframes(str(tmp_path), bp, str(cast), str(tmp_path))
    frame = tmp_path / "02_keyframes/kf_S1.jpg.references.json"
    attached = json.loads(frame.read_text(encoding="utf8"))["references"]
    assert [r["id"] for r in attached] == ["cast-sheet", "D", "master", "prop"]
    assert [r["id"] for r in attached[0]["sources"]] == ids[:3]
    assert [r["sourceSha256"] for r in attached[0]["sources"]] == [sha(cast / (i + ".jpg")) for i in ids[:3]]
    assert [r["sha256"] for r in attached] == [
        hashlib.sha256(base64.b64decode(a.split(",")[1])).hexdigest() for a in sent[0]["image"]
    ]
    assert "P1=A, P2=B, P3=C" in sent[0]["prompt"]
    paths, meta = runner._plan_references(shot, cast, bp, tmp_path)
    old, _ = driver._attachment_payload(paths, meta)
    image.new("RGB", (24, 32), "white").save(cast / "A.jpg")
    fresh, _ = driver._attachment_payload(paths, meta)
    assert old[0] != fresh[0] and old[1:] == fresh[1:]

def test_v52_stage2_background_hold_never_cancels_or_reissues_siblings(tmp_path, media, monkeypatch):
    """Use real driver and runner with one worker; two unknown DP tasks never become second POSTs."""
    runner, driver, image = media
    ids = [f"S{i:02d}" for i in range(1, 8)]
    frames = tmp_path / "02_keyframes"
    frames.mkdir()
    reports = tmp_path / "04_qc_reports"
    production = tmp_path / "03_production"
    clips = production / "clips_raw"
    marker = production / "stage2_media_state.json"
    bp = dict(episode_id="pilot", shots=[dict(id=sid, dur=6, vprompt=sid) for sid in ids])
    records = []
    for i, sid in enumerate(ids):
        frame = frames / f"kf_{sid}.jpg"
        image.new("RGB", (12, 12), (i*25, 0, 0)).save(frame)
        records.append(dict(id=sid, status="locked", imageSha256=sha(frame)))
    save(reports / "scene_qc.json", dict(scenes=records))
    save(reports / "gate1_score.json", dict(verdict="PASS", score=98, hard_fails=[]))
    posts, polls = [], []
    held = {"S04", "S05"}

    def wire(method, url, key, body=None, **kw):
        if method == "POST":
            sid = body["prompt"]
            posts.append((sid, kw["request_key"]))
            assert sid in ids and len(posts) <= 7
            return dict(id=sid)
        assert method == "GET"
        sid = url.rsplit("/", 1)[-1]
        polls.append(sid)
        if sid in held:
            return dict(id=sid, status="failed", execution={"state": "paused_unknown"},
                        error={"code": "media_submission_unknown", "category": "network",
                               "acceptance": "unknown", "message": "private provider detail"})
        return dict(id=sid, status="succeeded", video_url="/" + sid + ".mp4")

    monkeypatch.setattr(driver, "http_json", wire)
    monkeypatch.setattr(driver, "download_binary",
                        lambda url, origin, key, out, **kw: Path(out).write_bytes(url.encode()))
    monkeypatch.setattr(driver, "clip_info", lambda f: dict(duration=6, width=720, height=1280))
    monkeypatch.setattr(runner, "probe_clip", driver.clip_info)
    with pytest.raises(RuntimeError, match="S04, S05"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp, max_workers=1)
    assert [i for i, _ in posts] == ids and len({key for _, key in posts}) == 7
    assert polls == ids
    assert not (production / "forensic_whisper.json").exists()
    state = json.loads(marker.read_text())
    assert state["status"] == "blocked" and "private provider detail" not in str(state)
    assert state["scenes"]["S04"] == dict(status="paused_unknown", category="network", acceptance="unknown")
    assert state["scenes"]["S05"]["status"] == "paused_unknown"
    assert state["scenes"]["S06"]["status"] == state["scenes"]["S07"]["status"] == "ready"
    preserved = {sid: sha(clips / f"{sid}_muse_raw.mp4") for sid in ids if sid not in held}
    with pytest.raises(RuntimeError, match="Stage 2 incomplete"):
        runner.run_stage3_assemble_and_inspect(str(tmp_path), bp, {}, "", "")
    # A local unverified video must not clear a pending Router receipt.
    (clips / "S05_muse_raw.mp4").write_bytes(b"unverified-video")
    held.remove("S04")
    with pytest.raises(RuntimeError, match="S05"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp, max_workers=1)
    assert polls[7:] == ["S04", "S05"] and len(posts) == 7
    held.clear()
    assert set(runner.run_stage2_shoot_and_whisper(str(tmp_path), bp, max_workers=1)) == set(ids)
    assert polls[9:] == ["S05"] and len(posts) == 7
    assert (clips / "S05_muse_raw.mp4").read_bytes() == b"/S05.mp4"
    assert json.loads(marker.read_text())["status"] == "complete"
    assert all(sha(clips / f"{sid}_muse_raw.mp4") == digest for sid, digest in preserved.items())


def test_stage1_preserves_pending_intent_and_independent_shots(tmp_path, media, monkeypatch):
    runner, driver, image = media
    cast = tmp_path / "inputs"
    cast.mkdir()
    ref = cast / "actor.jpg"
    image.new("RGB", (16, 16), "blue").save(ref)
    data = base64.b64encode(ref.read_bytes()).decode()
    save(cast / "cast.json", [dict(id="A", name="A", files=["actor.jpg"])])
    bp = dict(episode_id="EP", shots=[
        dict(id="S01", cast_ids=["A"]), dict(id="S02", cast_ids=["A"], depends_on=["S01"]),
        dict(id="S03", cast_ids=["A"]), dict(id="S04", cast_ids=["A"])])
    posts, polls = [], []
    unresolved = True

    def wire(method, url, key, body=None, **kw):
        if method == "POST":
            posts.append(kw["request_key"])
            return dict(id=str(len(posts)))
        sid = url.rsplit("/", 1)[-1]
        polls.append(sid)
        if sid == "1" and unresolved:
            return dict(id=sid, status="failed", execution={"state": "paused_unknown"},
                        error={"category": "service", "acceptance": "unknown"})
        return dict(id=sid, status="succeeded", result=dict(data=[{"b64_json": data}]))

    monkeypatch.setattr(driver, "http_json", wire)
    frames = tmp_path / "02_keyframes"
    with pytest.raises(RuntimeError, match="S01, S02"):
        runner.run_stage1_keyframes(str(tmp_path), bp, str(cast), str(tmp_path), max_workers=1)
    assert len(posts) == 3 and polls == ["1", "2", "3"]
    assert all((frames / f"kf_{name}.jpg").exists() for name in ("S03", "S04"))
    assert not (frames / "kf_S02.jpg").exists()
    assert not (frames / "Check_KFs.jpg").exists()
    with pytest.raises(RuntimeError, match="Stage 1 incomplete"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path), bp)
    unresolved = False
    with pytest.raises(ValueError, match="waiting"):
        runner.run_stage1_keyframes(str(tmp_path), bp, str(cast), str(tmp_path), max_workers=1)
    assert len(posts) == 3 and polls[-1] == "1"
    save(tmp_path / "04_qc_reports/scene_qc.json", dict(scenes=[
        dict(id="S01", status="locked", imageSha256=sha(frames / "kf_S01.jpg"))]))
    runner.run_stage1_keyframes(str(tmp_path), bp, str(cast), str(tmp_path), max_workers=1)
    assert len(set(posts)) == len(posts) == 4 and polls[-1] == "4"
    assert (frames / "Check_KFs.jpg").exists()

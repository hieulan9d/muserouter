"""Offline hand-off between Studio's staged repair and the V52 media driver."""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

STUDIO = Path(__file__).resolve().parents[1] / "studio"
SERVER = STUDIO / "infinite_canvas/packages/server"
DRIVER = STUDIO / "swarm_templates/nam-drama-muse-v52/02_Cong_Cu_Va_Scripts/muse_driver.py"
BP = Path("01_blueprint/episode_blueprint.json")
FRAMES = Path("02_keyframes")
FRAME = FRAMES / "kf_S01.jpg"
RAW = FRAMES / "kf_S01.jpg.raw.jpg"
INTENT = FRAMES / "kf_S01.jpg.raw.jpg.request.json"


@pytest.fixture
def driver(monkeypatch):
    pytest.importorskip("PIL.Image")
    spec = importlib.util.spec_from_file_location("v52_test_driver", DRIVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("SWARM_REPAIR_RECEIPT", "1")
    monkeypatch.setattr(module, "load_muse_config", lambda: ("https://offline.invalid/v1", "fake"))
    return module


@pytest.fixture
def run(tmp_path):
    if not shutil.which("node") or not (SERVER / "node_modules/tsx").exists():
        pytest.skip("Studio's Node + tsx dependencies are not installed")
    (tmp_path / BP.parent).mkdir()
    (tmp_path / FRAMES).mkdir()
    shots = [{"id": sid, "kf_prompt": "original"} for sid in ("S01", "S02")]
    (tmp_path / BP).write_text(json.dumps({"shots": shots}), encoding="utf8")
    for name in ("kf_S01.jpg", "kf_S02.jpg", "Check_KFs.jpg"):
        (tmp_path / FRAMES / name).write_bytes(b"original")
    return tmp_path


def stage(run, prompt="repair", sid="S01"):
    script = """
        import { stageKeyframeRepair } from './src/server/swarm-workflow.ts';
        const [run, id, prompt] = process.argv.slice(1);
        const repair = await stageKeyframeRepair(run, [id], {[id]: prompt});
        process.stdout.write(repair.staged);
    """
    output = subprocess.check_output(
        ["node", "--import", "tsx", "--input-type=module", "-e", script, str(run), sid, prompt],
        cwd=SERVER, text=True, encoding="utf8", timeout=30,
    )
    revised = Path(output)
    bp = json.loads((revised / BP).read_text(encoding="utf8"))
    next(s for s in bp["shots"] if s["id"] == sid)["kf_prompt"] = prompt
    (revised / BP).write_text(json.dumps(bp), encoding="utf8")
    return revised


def test_interrupted_repair_keeps_task_and_checks_reference_bytes(driver, run, monkeypatch):
    ref = run / "ref.jpg"
    driver.Image.new("RGB", (8, 8), "red").save(ref)
    buf = io.BytesIO()
    driver.Image.new("RGB", (8, 8), "white").save(buf, "JPEG")
    result = {"data": [{"b64_json": base64.b64encode(buf.getvalue()).decode()}]}
    calls = []

    def transport(method, url, *args, **kwargs):
        calls.append(method)
        if method == "POST":
            return {"id": "remote-1"}
        assert url.endswith("/remote-1")
        if len(calls) == 2:
            raise InterruptedError("simulated interruption")
        return {"status": "succeeded", "result": result}

    monkeypatch.setattr(driver, "http_json", transport)
    first = stage(run)
    with pytest.raises(InterruptedError):
        driver.muse_gen_keyframe("ep_S01", "repair", [ref], str(first / RAW))
    state = json.loads((first / INTENT).read_text(encoding="utf8"))
    assert state["taskId"] == "remote-1"
    # A newer partial edit of another shot holds only the original S01.
    other = stage(run, sid="S02")
    assert (other / FRAME).read_bytes() == b"original"
    assert not (stage(run, "different") / INTENT).exists()
    resumed = stage(run)
    resumed = stage(run)  # A second interruption before the next poll.
    assert json.loads((resumed / INTENT).read_text(encoding="utf8")) == state
    driver.muse_gen_keyframe("ep_S01", "repair", [ref], str(resumed / RAW))
    assert (resumed / RAW).is_file()
    assert calls == ["POST", "GET", "GET"]
    # Even after download but before processing, changed references must not reuse raw data.
    driver.Image.new("RGB", (8, 8), "blue").save(ref)
    with pytest.raises(RuntimeError, match="đối soát"):
        driver.muse_gen_keyframe("ep_S01", "repair", [ref], str(resumed / RAW))
    assert calls == ["POST", "GET", "GET"]
    # Model the runner's normal cleanup after resizing: only the receipt survives.
    (resumed / FRAME).write_bytes((resumed / RAW).read_bytes())
    (resumed / RAW).unlink()
    (resumed / INTENT).unlink()
    (resumed / FRAMES / "Check_KFs.jpg").write_bytes(b"sheet before publish")
    again = stage(run)
    assert not (again / FRAME).exists() and not (again / RAW).exists()
    with pytest.raises(RuntimeError, match="đối soát"):
        driver.muse_gen_keyframe("ep_S01", "repair", [ref], str(again / RAW))
    assert calls == ["POST", "GET", "GET"]
    driver.Image.new("RGB", (8, 8), "red").save(ref)
    driver.muse_gen_keyframe("ep_S01", "repair", [ref], str(again / RAW))
    assert calls == ["POST", "GET", "GET", "GET"]
    assert (run / FRAME).read_bytes() == b"original"


def test_lost_post_looks_up_key_and_terminal_failure_retires_intent(driver, run, monkeypatch):
    keys = []

    def transport(method, url, *args, **kwargs):
        if method == "POST":
            assert not keys, "uncertain POST replayed"
            keys.append(kwargs["request_key"])
            raise TimeoutError
        if url.endswith("/by-key/current"):
            keys.append(kwargs["request_key"])
            return {"id": "remote-2"}
        assert url.endswith("/remote-2")
        return {"status": "failed"}

    monkeypatch.setattr(driver, "http_json", transport)
    with pytest.raises(TimeoutError):
        driver.muse_gen_keyframe("ep_S01", "repair", [], str(stage(run) / RAW))
    with pytest.raises(RuntimeError, match="failed"):
        driver.muse_gen_keyframe("ep_S01", "repair", [], str(stage(run) / RAW))
    assert len(keys) == 2 and keys[0] == keys[1]
    assert not (stage(run) / INTENT).exists()


def test_partial_batch_never_mistakes_an_unchanged_shot_for_a_repair(run):
    first = stage(run, sid="S02")
    (first / FRAMES / "kf_S02.jpg").write_bytes(b"completed")
    assert not (stage(run, "original") / FRAME).exists()
    # No signed request receipt: fail closed rather than use or regenerate the image.
    with pytest.raises(subprocess.CalledProcessError):
        stage(run, sid="S02")


def test_uncertain_post_never_replays_under_another_or_unknown_key(driver, run, monkeypatch):
    calls = []

    def lost(method, *args, **kwargs):
        calls.append(method)
        raise TimeoutError

    monkeypatch.setattr(driver, "http_json", lost)
    first = stage(run)
    with pytest.raises(TimeoutError):
        driver.muse_gen_keyframe("ep_S01", "repair", [], str(first / RAW))
    saved = (first / INTENT).read_text(encoding="utf8")
    assert "fake" not in saved
    monkeypatch.setattr(driver, "load_muse_config", lambda: ("https://offline.invalid/v1", "changed"))
    second = stage(run)
    with pytest.raises(RuntimeError, match="đối soát"):
        driver.muse_gen_keyframe("ep_S01", "repair", [], str(second / RAW))
    legacy = json.loads(saved)
    del legacy["credentialScope"]
    (second / INTENT).write_text(json.dumps(legacy), encoding="utf8")
    with pytest.raises(RuntimeError, match="đối soát"):
        driver.muse_gen_keyframe("ep_S01", "repair", [], str(stage(run) / RAW))
    assert calls == ["POST"]


def test_published_repairs_do_not_resurrect_older_pending_requests(run):
    script = """
        import { stageKeyframeRepair } from './src/server/swarm-workflow.ts';
        import { writeFile } from 'node:fs/promises';
        import path from 'node:path';
        const run = process.argv[1];
        const repair = await stageKeyframeRepair(run, ['S01'], {S01: 'original'});
        const out = path.join(repair.staged, '02_keyframes');
        await writeFile(path.join(out, 'kf_S01.jpg'), 'changed');
        await writeFile(path.join(out, 'kf_S01.jpg.raw.jpg.receipt.json'), '{}');
        await writeFile(path.join(out, 'Check_KFs.jpg'), 'sheet');
        await repair.publish();
    """
    first = stage(run, "original")
    (first / INTENT).write_text('{"taskId":"old"}', encoding="utf8")
    subprocess.run(
        ["node", "--import", "tsx", "--input-type=module", "-e", script, str(run)],
        cwd=SERVER, check=True, timeout=30,
    )
    assert (run / FRAME).read_bytes() == b"changed"
    assert not (stage(run, "original") / INTENT).exists()

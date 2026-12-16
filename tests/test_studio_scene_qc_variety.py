"""Verify the real Studio variety check and V52 image dispatch boundary offline."""
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

STUDIO = Path(__file__).resolve().parents[1] / "studio"
SERVER = STUDIO / "infinite_canvas/packages/server"
SCRIPTS = STUDIO / "swarm_templates/nam-drama-muse-v52/02_Cong_Cu_Va_Scripts"
BP = Path("01_blueprint/episode_blueprint.json")
FRAMES = Path("02_keyframes")


def test_81_variety_and_actual_stage1_dispatch(tmp_path, monkeypatch):
    image = pytest.importorskip("PIL.Image")
    if not shutil.which("node") or not (SERVER / "node_modules/tsx").exists():
        pytest.skip("Studio Node dependencies are unavailable")
    project = tmp_path
    run = project / "run"
    scripts = run / ".snapshot/pack/02_Cong_Cu_Va_Scripts"
    scripts.mkdir(parents=True)
    shutil.copyfile(SCRIPTS / "variety_ledger_tool.py", scripts / "variety_ledger_tool.py")
    (run / BP.parent).mkdir()
    (run / FRAMES).mkdir()
    ids = [f"S{i:02}" for i in range(1, 8)]
    bp = dict(episode_id="fixture", target_duration_sec=44, hook_mode="SILENT_CONTRAST",
              setting="courtyard", reveal_prop="tin box",
              shots=[dict(id=s, dur=8 if i == 0 else 6, kf_prompt="original", cast_ids=[])
                     for i, s in enumerate(ids)])
    (run / BP).write_text(json.dumps(bp), encoding="utf8")
    ledger = {"episodes": [
        dict(episode_id="run_canh_02", setting="kitchen", reveal_prop="letter"),
        dict(episode_id="run_canh_03", setting="street", reveal_prop="keys"),
    ]}
    (project / "SERIES_VARIETY_LEDGER.json").write_text(json.dumps(ledger), encoding="utf8")
    for i, sid in enumerate(ids):
        image.new("RGB", (24, 24), (i * 20, 90, 20)).save(run / FRAMES / f"kf_{sid}.jpg")
    image.new("RGB", (24, 24)).save(run / FRAMES / "Check_KFs.jpg")

    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("offline_v52_runner", SCRIPTS / "swarm_episode_runner_template.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    submissions = []
    video = []

    def fake_image(sid, prompt, refs, out, **_kwargs):
        submissions.append((sid.rsplit("_", 1)[-1], prompt))
        image.new("RGB", (24, 24), (10, 10, 200)).save(out)
        return out

    def reject_video(*args, **kwargs):
        video.append(args)
        pytest.fail("unexpected video dispatch")

    monkeypatch.setattr(runner, "muse_gen_keyframe", fake_image)
    monkeypatch.setattr(runner, "muse_gen_video", reject_video)
    monkeypatch.setattr(runner, "W", 144)
    monkeypatch.setattr(runner, "H", 256)

    script = """
      import assert from 'node:assert/strict';
      import path from 'node:path';
      import {readFile, writeFile} from 'node:fs/promises';
      import {checkGateVariety, requestQcReport, planSceneQc, stageKeyframeRepair}
        from './src/server/swarm-workflow.ts';
      const [project,run,baseline,python,index] = process.argv.slice(1);
      const bpPath = '01_blueprint/episode_blueprint.json';
      const report = await checkGateVariety(project, run, python, AbortSignal.timeout(15000), path.join(baseline,bpPath));
      assert.equal(report.status,'PASS');
      assert.equal(report.duration_check.shots_duration_sum_sec,44);
      assert.deepEqual(report.checked_against_recent_episodes,['run_canh_02','run_canh_03']);
      const bp = JSON.parse(await readFile(path.join(baseline,bpPath),'utf8'));
      const ids = bp.shots.map(s=>s.id);
      const targets = index === '0' ? ids.slice(2) : ['S06'];
      const fixes = ['white lace sleeves','remove woven mat','correct sleeves and closed tin',
                    'visible stacks in open tin and check hands','back_left and remove woven mat'];
      const qc = {score:81, notes:'evidence reviewed', verdict:'FAIL', hard_fails:[], redo_shots:targets,
        scenes:ids.map((id,i)=>({id,score:81,findings:targets.includes(id)
          ? [{category:'continuity',severity:'blocking',evidence:'visible fixture',repair:fixes[i-2],preserve:'table and accepted items'}]
          : i<2 ? [{category:'framing',severity:'warning',evidence:'two bowls',repair:'optional',preserve:'original'}] : []}))};
      const wrapped = JSON.stringify({choices:[{message:{content:JSON.stringify(qc)}}]});
      const accepted = await requestQcReport(async()=>wrapped, async()=>{}, AbortSignal.timeout(10000), ids);
      const plan = planSceneQc(accepted,ids);
      const stage = await stageKeyframeRepair(run,[...plan.keys()],undefined,baseline);
      const next = JSON.parse(await readFile(path.join(stage.staged,bpPath),'utf8'));
      for(const shot of next.shots) if(plan.has(shot.id)) shot.kf_prompt=plan.get(shot.id);
      await writeFile(path.join(stage.staged,bpPath),JSON.stringify(next));
      process.stdout.write(stage.staged);
    """

    def stage(baseline, index):
        result = subprocess.check_output(
            ["node", "--import", "tsx", "--input-type=module", "-e", script,
             str(project), str(run), str(baseline), sys.executable, str(index)],
            cwd=SERVER, timeout=45, text=True, encoding="utf8",
        )
        candidate = Path(result)
        prepared = json.loads((candidate / BP).read_text(encoding="utf8"))
        runner.run_stage1_keyframes(str(candidate), prepared, str(tmp_path), str(tmp_path), max_workers=1)
        return candidate

    def digests(root, shots=ids):
        return [hashlib.sha256((root / FRAMES / f"kf_{sid}.jpg").read_bytes()).digest() for sid in shots]

    original = digests(run)
    first = stage(run, 0)
    assert [sid for sid, _ in submissions] == ids[2:]
    assert len({prompt for _, prompt in submissions}) == 5
    assert digests(first, ids[:2]) == original[:2]
    second = stage(first, 1)
    assert [sid for sid, _ in submissions] == [*ids[2:], "S06"]
    untouched = [sid for sid in ids if sid != "S06"]
    assert digests(second, untouched) == digests(first, untouched)
    assert digests(run) == original
    # This harness invokes real Stage 1, not the full Studio run-loop or Gate 2.
    assert not video

"""Offline candidates in actual Studio Gate 2 staging/promotion entry points."""
import shutil
import subprocess
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[1] / "studio/infinite_canvas/packages/server"


def test_only_failed_clip_selected_and_live_kept_until_promotion(tmp_path):
    if not shutil.which("node") or not (SERVER / "node_modules/tsx").exists():
        pytest.skip("Studio Node dependencies unavailable")
    script = """
    import {strict as assert} from 'node:assert';
    import {mkdir,readFile,writeFile,rename,cp} from 'node:fs/promises';
    import path from 'node:path';
    import {createHash} from 'node:crypto';
    import {stageVideoRepair,videoRepairDir,publishVideoRepair} from './src/server/swarm-video-repair.ts';
    import {targetClipRetakes} from './src/server/swarm-workflow.ts';
    const run = process.argv[1], ids=['S01','S02','S03'];
    const clips = dir => path.join(dir,'03_production','clips_raw');
    await mkdir(clips(run),{recursive:true});
    await mkdir(path.join(run,'01_blueprint'));
    await mkdir(path.join(run,'02_keyframes'));
    await writeFile(path.join(run,'01_blueprint','episode_blueprint.json'),'{}');
    const file=(root,id)=>path.join(clips(root),id+'_muse_raw.mp4');
    for(const id of ids) {
        await writeFile(file(run,id),id);
        await writeFile(file(run,id)+'.scene.json',JSON.stringify({status:"artifact_ready"}));
        await writeFile(path.join(run,'02_keyframes','kf_'+id+'.jpg'),id);
    }
    const final = dir=>path.join(dir,'03_production','episode_final.mp4');
    await writeFile(final(run),'original');
    await writeFile(path.join(run,'03_production','forensic_whisper.json'),'{}');
    const editOnly=await stageVideoRepair(run,run,[],ids);
    const edit=videoRepairDir(run,editOnly);
    for(const id of ids) assert.equal(await readFile(file(edit,id),'utf8'),id);
    assert.equal(await readFile(path.join(edit,'03_production','forensic_whisper.json'),'utf8'),'{}');

    const failures=[
      {id:'S01',findings:[{category:'transition',severity:'blocking'}]},
      {id:'S02',findings:[{category:'identity',severity:'blocking'}]},
      {id:'S03',findings:[{category:'distortion',severity:'warning'}]},
    ];
    const targets=targetClipRetakes(failures);
    assert.deepEqual(targets,['S02']);
    const stage=await stageVideoRepair(run,run,targets,ids);
    const next=videoRepairDir(run,stage);
    await assert.rejects(()=>readFile(file(next,'S02')),e=>e.code==='ENOENT');
    assert.equal(await readFile(file(next,'S01'),'utf8'),'S01');
    assert.equal(await readFile(file(next,'S03'),'utf8'),'S03');
    assert.equal(await readFile(file(run,'S02'),'utf8'),'S02');
    await assert.rejects(()=>publishVideoRepair(run,stage),/Missing/);
    assert.equal(await readFile(final(run),'utf8'),'original');
    await writeFile(file(next,'S02'),'retake S02');
    await writeFile(final(next),'approved');
    await assert.rejects(()=>publishVideoRepair(run,stage,'stale'),/changed/);
    assert.equal(await readFile(final(run),'utf8'),'original');
    const parent=path.dirname(next);
    await cp(path.join(next,'03_production'),path.join(parent,'promotion-ready'),{recursive:true});
    await rename(path.join(run,'03_production'),path.join(parent,'original-production')); // simulated crash
    const digest=createHash('sha256').update('approved').digest('hex');
    assert.equal(await publishVideoRepair(run,stage,digest),'03_production/episode_final.mp4');
    assert.equal(await publishVideoRepair(run,stage,digest),'03_production/episode_final.mp4'); // repeat after marker crash

    assert.equal(await readFile(file(run,'S02'),'utf8'),'retake S02');
    assert.equal(await readFile(file(run,'S01'),'utf8'),'S01');
    """
    subprocess.run(
        ["node", "--import", "tsx", "--input-type=module", "-e", script, str(tmp_path)],
        cwd=SERVER, check=True, timeout=45,
    )

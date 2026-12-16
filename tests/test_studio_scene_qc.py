"""Exercise Studio's Gate-1 parser, repair cohort and filesystem staging offline."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[1] / "studio/infinite_canvas/packages/server"


def test_scene_qc_81_and_followup_repair(tmp_path):
    if not shutil.which("node") or not (SERVER / "node_modules/tsx").exists():
        pytest.skip("Studio Node dependencies are unavailable")
    script = """
    import {strict as assert} from 'node:assert';
    import {mkdir, copyFile, readFile, writeFile} from 'node:fs/promises';
    import path from 'node:path';
    import {createHash} from 'node:crypto';
    import {stageKeyframeRepair, requestQcReport, planSceneQc, fillEpisodeDuration, applyRefinedShots, checkGateVariety, prepareKeyframeWork,isSceneVisuallyLocked}
        from './src/server/swarm-workflow.ts';
    const run = process.argv[1], ids = ['S01','S02','S03','S04','S05','S06','S07'];
    const bpRel = '01_blueprint/episode_blueprint.json';
    const bp = {episode_id:'fixture44',target_duration_sec:44, hook_mode:'SILENT_CONTRAST', setting:'kitchen', reveal_prop:'tin',
        shots:ids.map((id,i)=>({id,dur:i===0?8:6,cast_ids:['first'],kf_prompt:'original'}))};
    assert.equal(fillEpisodeDuration(bp),undefined);
    assert.equal(fillEpisodeDuration({...bp,target_duration_sec:undefined}),44);
    assert.throws(()=>fillEpisodeDuration({...bp,target_duration_sec:Infinity}));
    assert.throws(()=>fillEpisodeDuration({...bp,target_duration_sec:42}));
    await mkdir(path.join(run,'01_blueprint'),{recursive:true});
    await mkdir(path.join(run,'02_keyframes'),{recursive:true});
    await writeFile(path.join(run,bpRel), JSON.stringify(bp));
    const tools = path.join(run,'.snapshot','pack','02_Cong_Cu_Va_Scripts');
    await mkdir(tools,{recursive:true});
    await copyFile(process.argv[3],path.join(tools,'variety_ledger_tool.py'));
    await writeFile(path.join(run,'SERIES_VARIETY_LEDGER.json'),JSON.stringify({episodes:[
        {episode_id:'run_canh_02',hook_mode:'M01_REACTION',setting:'studio',reveal_prop:'paper'},
        {episode_id:'run_canh_03',hook_mode:'M02_P1',setting:'garden',reveal_prop:'chair'},
    ]}));
    const variety = await checkGateVariety(run,run, process.argv[2], AbortSignal.timeout(30000));
    assert.equal(variety.status,'PASS');
    assert.deepEqual(JSON.parse(await readFile(path.join(run,'04_qc_reports','variety_check.json'))),variety);

    const frame = (root,id) => path.join(root,'02_keyframes','kf_'+id+'.jpg');
    const sheet = root => path.join(root,'02_keyframes','Check_KFs.jpg');
    await Promise.all(ids.map(id=>writeFile(frame(run,id),id)));
    await writeFile(sheet(run),'original sheet');
    const hash = async (root,id) => createHash('sha256').update(await readFile(frame(root,id))).digest('hex');
    const before = await Promise.all(ids.map(id=>hash(run,id)));
    const fixes = ['áo ren tay dài','bỏ đế lót','đóng hộp','hộp mở và tiền','ngồi back_left'];
    const report = (targets, score=81) => ({score,notes:'Variety PASS 44s',hard_fails:[],verdict:'FAIL',
        redo_shots:targets,scenes:ids.map((id,i)=>({id,score,findings:targets.includes(id)
        ? [{severity:'blocking',category:'continuity',evidence:'visible fixture',repair:fixes[i-2],preserve:'giữ chi tiết đạt'}]
        : i<2 ? [{severity:'warning',category:'framing',evidence:'two bowls',repair:'optional',preserve:'original'}] : []}))});
    const wrap = value => JSON.stringify({choices:[{message:{content:JSON.stringify(value)}}]});
    const parse = req => requestQcReport(req, async()=>{}, AbortSignal.timeout(10000), ids);
    let tries=0;
    const first=await parse(async()=>wrap(tries++===0 ? null : report(ids.slice(2))));
    assert.equal(tries,2);
    assert.equal(planSceneQc(report(['S05'],95),ids).size,1);
    const high=report(['S05'],99);
    assert.equal(isSceneVisuallyLocked({...high,verdict:'PASS'},high.scenes[4]),false);
    assert.equal(isSceneVisuallyLocked({...high,verdict:'PASS'},high.scenes[0]),true);

    await assert.rejects(()=>parse(async()=>wrap({...first,redo_shots:['BAD']})),/redo_shots/);
    const work={};
    prepareKeyframeWork(work,'director','gate1-abc',['S03','S04']);
    const saved=JSON.parse(JSON.stringify(work));
    prepareKeyframeWork(saved,'director','gate1-abc',['S03','S04']);
    assert.deepEqual(saved.keyframeAttempts,{S03:1,S04:1});
    assert.throws(()=>prepareKeyframeWork(saved,'director','gate1-def',['S03']),/chưa hoàn tất/);
    delete saved.keyframeWork;
    prepareKeyframeWork(saved,'director','gate1-def',['S03']);
    assert.deepEqual(saved.keyframeAttempts,{S03:2,S04:1});
    const submits = [];
    let videoCalls=0;
    async function repair(results, base, label) {
        const selected=planSceneQc(results,ids);
        const stage=await stageKeyframeRepair(run,[...selected.keys()],undefined,base);
        const revised=JSON.parse(await readFile(path.join(stage.staged,bpRel),'utf8'));
        const updated=applyRefinedShots(revised.shots,[...selected].map(([id,kf_prompt])=>
            ({id,kf_prompt,cast_ids:['first','Linh']})),stage.targets);
        assert.deepEqual([...updated],[...selected.keys()]);
        assert.deepEqual(revised.shots[0].cast_ids,['first']);
        for(const shot of revised.shots) {
            // Same cache boundary as Stage 1: provider only gets a call for an absent output.
            try { await readFile(frame(stage.staged,shot.id)); }
            catch(e) { if(e.code!=='ENOENT') throw e; submits.push(shot.id); await writeFile(frame(stage.staged,shot.id),label); }
        }
        await writeFile(sheet(stage.staged),label);
        return stage.staged;
    }
    const one=await repair(first,run,'r1');
    assert.deepEqual(submits,ids.slice(2));
    assert.deepEqual(await Promise.all(ids.slice(0,2).map(id=>hash(one,id))),before.slice(0,2));
    assert.deepEqual(await Promise.all(ids.map(id=>hash(run,id))),before);
    const two=await repair(report(['S06']),one,'r2');
    assert.deepEqual(submits,[...ids.slice(2),'S06']);
    assert.equal(await hash(one,'S05'),await hash(two,'S05'));
    if(first.score>=95 && !planSceneQc(first,ids).size && first.verdict==='PASS') videoCalls++;
    assert.equal(videoCalls,0);
    """
    tool = SERVER.parents[2] / "swarm_templates/nam-drama-muse-v52/02_Cong_Cu_Va_Scripts/variety_ledger_tool.py"
    subprocess.run(
        ["node", "--import", "tsx", "--input-type=module", "-e", script, str(tmp_path), sys.executable, str(tool)],
        cwd=SERVER, check=True, timeout=45,
    )

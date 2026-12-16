"""Rank full-chain proofs and validate scoped repair dispatch contract offline."""
import shutil
import subprocess
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[1] / "studio/infinite_canvas/packages/server"


def test_proven_compatible_winner_keeps_neighbor_hashes_and_rejects_hard_fail():
    if not shutil.which("node") or not (SERVER / "node_modules/tsx").exists():
        pytest.skip("Studio Node dependencies unavailable")
    subprocess.run(
        ["node", "--import", "tsx", "--input-type=module", "-e", """
        import {strict as assert} from 'node:assert';
        import {mandatoryLocks, bestCompatibleChain, storyInputs, provenanceDigest} from './src/server/swarm-version-ranking.ts';
        import {sceneChange} from './src/server/swarm-scenes.ts';
        const ids=['S01','S02','S03'], hex=c=>c.repeat(64);
        const checks=mandatoryLocks.map(lock=>({lock,status:'pass',evidence:'matched the provided visual lock'}));
        const scope=(story,refs)=>provenanceDigest({story:storyInputs(story),refs});
        const original={shots:[{id:'S01',kf_prompt:'original',action:'leave',props:[{id:'tin',after:'closed'}]}]};
        const notes={shots:[{...original.shots[0],kf_prompt:'same story, improve composition'}]};
        const edited={shots:[{...original.shots[0],props:[{id:'tin',after:'open'}]}]};
        assert.equal(scope(original,['x']),scope(notes,['x']));
        assert.notEqual(scope(original,['x']),scope(edited,['x']));
        assert.notEqual(scope(original,['x']),scope(original,['y']));
        const input=scope(original,['x']);
        const cut=(score,media,inputId=input)=>({input:inputId,media,version:provenanceDigest(media),proof:{
            score,verdict:'PASS',hard_fails:[],scenes:ids.map(id=>({id,score,findings:[],checks})),
        }});
        const live=cut(97,{S01:hex('a'),S02:hex('b'),S03:hex('c')});
        const lower=cut(96,{S01:hex('a'),S02:hex('d'),S03:hex('c')});
        assert.equal(bestCompatibleChain(lower,live,ids),'incumbent');
        assert.equal(bestCompatibleChain({...lower,proof:{...live.proof}},live,ids),'incumbent');
        const higher=cut(98,lower.media);
        assert.equal(bestCompatibleChain(higher,live,ids),'candidate');
        assert.equal(higher.media.S01,live.media.S01);
        assert.equal(higher.media.S03,live.media.S03);
        const unproven=structuredClone(higher);
        unproven.proof.scenes[1].checks.pop();
        assert.equal(bestCompatibleChain(unproven,live,ids),'ineligible');
        const hard=structuredClone(higher);
        hard.proof.score=100;
        hard.proof.scenes[1].checks.find(c=>c.lock==='identity').status='fail';
        assert.equal(bestCompatibleChain(hard,live,ids),'ineligible');
        const reports=structuredClone(higher);
        reports.proof.scenes[1].findings=[{severity:'blocking'}];
        assert.equal(bestCompatibleChain(reports,live,ids),'ineligible');
        assert.equal(bestCompatibleChain(cut(96,lower.media,scope(edited,['x'])),live,ids),'candidate');
        const action={commandId:'d7d54165-d173-4576-bd2a-da0ee48bf82a',revision:3,scene:'S02',action:'repair_image',feedback:'keep all other scenes'};
        assert.equal(sceneChange.parse(action).scene,'S02');
        assert.equal(sceneChange.parse({...action,action:'repair_video'}).action,'repair_video');
        assert.throws(()=>sceneChange.parse({...action,action:'repair_video',feedback:'x'.repeat(4001)}));
        assert.equal(sceneChange.parse({...action,action:'repair_video',feedback:'x'.repeat(4000)}).feedback.length,4000);
        assert.throws(()=>sceneChange.parse({...action,scene:'../S02'}));
        assert.throws(()=>sceneChange.parse({...action,scene:['S01','S02']}));
        """],cwd=SERVER,check=True,timeout=45,
    )

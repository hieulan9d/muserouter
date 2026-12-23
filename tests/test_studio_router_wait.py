"""Studio worker against a temporary filesystem and offline Router HTTP."""
import shutil
import subprocess
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[1] / "studio/infinite_canvas/packages/server"

@pytest.mark.parametrize("uncertain_after_dispatch", [False, True])
def test_wait_survives_restart_cancel_and_uncertain_is_not_replayed(tmp_path, uncertain_after_dispatch):
    if shutil.which("node") is None or not (SERVER / "node_modules/tsx").exists():
        pytest.skip("Studio Node dependencies required")
    script = r"""
      import assert from 'node:assert/strict';
      import http from 'node:http';
      import path from 'node:path';
      import {mkdir,writeFile,readFile} from 'node:fs/promises';
      import {resumeRouterWaitingRuns,controlProduction} from './src/server/swarm-workflow.ts';
      import {routerAvailability,routerWaitScope,persistRouterWait} from './src/server/swarm-router-wait.ts';
      const [dir,uncertain] = process.argv.slice(1);
      const project = 'persisted_demo';
      const p = path.join(dir,'swarms',project);
      let mode='unknown', posts=0, reads=0, blocked;
      const srv=http.createServer((q,r)=>{
        assert.equal(q.headers.authorization,'Bearer private-test');
        if(q.method==='GET'){
          reads++; assert.ok(q.url.startsWith('/v1/availability?kind=chat'));
          if(mode==='hold'){blocked=r;return;}
          r.end(JSON.stringify({state:mode,reason:'account',retry_after_seconds:10}));
        } else {
          posts++; assert.equal(q.url,'/v1/chat/completions');
          if(uncertain==='yes'){q.socket.destroy();return;}
          r.setHeader('content-type','text/event-stream');
          r.end(['data: {"choices":[{"index":0,"delta":{"content":"offline fixture"},"finish_reason":"stop"}]}','','data: [DONE]','',''].join(String.fromCharCode(10)));
        }
      });
      await new Promise(resolve=>srv.listen(0,'127.0.0.1',resolve));
      const base='http://127.0.0.1:' + srv.address().port;
      process.env.MUSE2API_URL=base;
      process.env.MUSE2API_API_KEY='private-test';
      const workflow={id:'fixture',name:'Fixture',agents:[{id:'writer',name:'Writer',folder:'writer'}],
          steps:[{id:'story',name:'Story',type:'agent',agentId:'writer',outputFormat:'text'}]};
      const read=async (runId)=>JSON.parse(await readFile(path.join(p,'runs',runId,'run.json'),'utf8'));
      const save=async (runId,run)=>writeFile(path.join(p,'runs',runId,'run.json'),JSON.stringify(run));
      const seed=async (id)=>{
        const folder=path.join(p,'runs',id,'.snapshot');
        await mkdir(folder,{recursive:true});
        await writeFile(path.join(folder,'workflow.json'),JSON.stringify(workflow));
        await writeFile(path.join(folder,'context.json'),'{"context":""}');
        const wait={version:1,ticket:id,stepId:'story',pollAt:0,onlySingleStep:false,kind:'chat',
            scope:routerWaitScope(id,base+'/v1','private-test'),feedback:[],editOnlyRetry:false};
        await save(id,{runId:id,projectId:project,status:'paused',currentStepId:'story',routerWait:wait,revision:1,
            title:'Pilot',brief:'offline only',sceneCount:1,mode:'auto',
            steps:[{stepId:'story',type:'agent',agentId:'writer',name:'Story',status:'pending',artifacts:[],logs:[]}]});
      };
      const waitFor=async(fn)=>{for(let i=0;i<100;i++){if(await fn())return;await new Promise(r=>setTimeout(r,25));}throw Error('time elapsed');};
      try{
        const cancel=new AbortController();
        let unblock;
        const committing=persistRouterWait(()=>new Promise(resolve=>{unblock=resolve;}),cancel.signal);
        cancel.abort(); // Cancel races after the disk write starts, before it returns.
        unblock();
        await assert.rejects(committing,{name:'AbortError'});
        await mkdir(p,{recursive:true});
        await writeFile(path.join(p,'project.json'),JSON.stringify({id:project,packId:'nam-drama-muse-v52'}));
        await seed('existing_wait');
        await seed('cancelled_wait');
        const storage={directory:dir,read:async()=>undefined};
        await controlProduction(storage,{projectId:project,runId:'cancelled_wait',revision:1,
          action:'cancel',commandId:'00000000-0000-4000-8000-000000000001'});
        await resumeRouterWaitingRuns(storage);
        await waitFor(async()=> (await read('existing_wait')).routerWait.pollAt>0);
        assert.equal(posts,0);
        assert.equal(reads,1);
        assert.equal((await read('cancelled_wait')).routerWait,undefined);
        assert.equal(routerAvailability(200,{state:'unknown'}).state,'not_ready');
        assert.equal(routerAvailability(502,null).state,'transport_unready');
        assert.equal(routerAvailability(404,null).state,'legacy');
        assert.equal(routerAvailability(401,null).state,'unauthorized');
        mode='ready';
        let run=await read('existing_wait');run.routerWait.pollAt=0;await save('existing_wait',run);
        const reopened={directory:dir,read:async()=>undefined};
        await resumeRouterWaitingRuns(reopened);
        await waitFor(async()=>['completed','failed'].includes((await read('existing_wait')).status));
        run=await read('existing_wait');
        assert.equal(run.routerWait,undefined);
        assert.equal(run.status,uncertain==='yes'?'failed':'completed',run.error);
        assert.equal(posts,1);
        await resumeRouterWaitingRuns(reopened);
        await new Promise(r=>setTimeout(r,50));
        assert.equal(posts,1);
        mode='hold';
        await seed('cancel_during_probe');
        await resumeRouterWaitingRuns(reopened);
        await waitFor(()=>Boolean(blocked));
        const active=await read('cancel_during_probe');
        await controlProduction(reopened,{projectId:project,runId:active.runId,revision:active.revision,
          action:'cancel',commandId:'00000000-0000-4000-8000-000000000002'});
        mode='ready'; blocked.end(JSON.stringify({state:'ready'}));
        await waitFor(async()=> (await read(active.runId)).status==='cancelled');
        assert.equal((await read(active.runId)).routerWait,undefined);
        await resumeRouterWaitingRuns({directory:dir,read:async()=>undefined});
        await new Promise(r=>setTimeout(r,50));
        assert.equal(posts,1);
      } finally {srv.closeAllConnections();srv.close();}
    """
    subprocess.run(["node", "--import", "tsx", "--input-type=module", "-e", script, str(tmp_path),
                    "yes" if uncertain_after_dispatch else "no"], cwd=SERVER, check=True, timeout=25)

import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { setTimeout as delay } from "node:timers/promises";
import test from "node:test";
import {requestQcReport} from "./swarm-workflow.js";
import {requestSwarmChat,validPlannedSceneCount,plannedSceneIssue,parsePlannedShots} from "./swarm-muse-chat.js";

async function withServer(
    serve:(req:IncomingMessage,res:ServerResponse)=>Promise<void>|void,
    run:(url:string)=>Promise<void>,
) {
    const server=createServer((req,res)=>{Promise.resolve(serve(req,res)).catch(error=>res.destroy(error));});
    server.listen(0,"127.0.0.1");
    await once(server,"listening");
    const address=server.address();
    if (!address || typeof address==="string") throw Error("Missing test address");
    try { await run("http://127.0.0.1:"+address.port+"/v1/chat/completions"); }
    finally { server.close(); server.closeAllConnections(); await once(server,"close"); }
}
const data=(x:unknown)=>"data: "+JSON.stringify(x)+"\r\n\r\n";
const chunk=(content:string,finish_reason:string|null=null)=>
    data({choices:[{index:0,delta:{content},finish_reason}]});
const send=(url:string,scope=true,deadline=1500,signal=new AbortController().signal)=>
    requestSwarmChat("POST",url,{"content-type":"application/json"},JSON.stringify({model:"muse-chat",stream:false}),
        signal,deadline,scope);

test("Muse SSE heartbeat keeps one POST alive past proxy idle, assembling split UTF-8 and complete text",async()=>{
    let posts=0, comments=0;
    await withServer(async(req,res)=>{
        posts++;
        assert.equal(req.headers["x-muse-sse-keepalive"],"1");
        assert.equal(req.headers.accept,"text/event-stream");
        const chunks=[];
        for await(const c of req) chunks.push(c);
        assert.equal(JSON.parse(Buffer.concat(chunks).toString()).stream,true);
        res.writeHead(200,{"content-type":"text/event-stream; charset=utf-8"});
        // A scaled-down proxy-like timer: total response spans far more than its nominal idle.
        let idle:ReturnType<typeof setTimeout>;
        const write=(x:string|Buffer)=>{
            clearTimeout(idle);
            idle=setTimeout(()=>res.destroy(new Error("proxy idle")),95);
            res.write(x);
        };
        for (let i=0;i<8;i++) { write(": keepalive\n\n"); comments++; await delay(20); }
        const out=Buffer.from(chunk("ảnh đèn"));
        const start=out.indexOf(Buffer.from("ả"));
        write(out.subarray(0,start+1));
        write(out.subarray(start+1));
        write(": keepalive\n\n");
        await delay(20);
        write(chunk(" sớm"));
        write(chunk("","stop"));
        clearTimeout(idle!);
        res.end("data: [DONE]\n\n");
    },async url=>{
        const response=await send(url);
        assert.equal(JSON.parse(response.data.toString()).choices[0].message.content,"ảnh đèn sớm");
    });
    assert.equal(posts,1);
    assert.equal(comments,8);
});

test("unscoped providers retain ordinary JSON, and Muse tolerates complete JSON",async()=>{
    let posts=0;
    await withServer(async(req,res)=>{
        const chunks=[];
        for await(const c of req) chunks.push(c);
        const scoped=++posts===2;
        assert.equal(JSON.parse(Buffer.concat(chunks).toString()).stream,scoped);
        assert.equal(req.headers["x-muse-sse-keepalive"],scoped?"1":undefined);
        res.writeHead(200,{"content-type":"application/json"}).end('{"choices":[{"message":{"content":"done"}}]}');
    },async url=>{
        for (const scoped of [false,true]) assert.equal(JSON.parse((await send(url,scoped)).data.toString()).choices[0].message.content,"done");
    });
    assert.equal(posts,2);
});

test("no replay: SSE errors, truncation, disconnect, timeout, abort",async()=>{
    for (const [response,check] of [
        ["error",/provider_failed/u],["partial",/full answer/u],
        ["disconnect",/ended early|socket hang up/u],["stall",/deadline/u],["abort",/aborted/u],
    ] as const) {
        let posts=0;
        const cancel=new AbortController();
        await withServer(async(_req,res)=>{
            posts++;
            res.writeHead(200,{"content-type":"text/event-stream"});
            res.write(chunk("partial content"));
            if(response==="error") res.end(data({error:{code:"provider_failed",message:"do not leak"}})+"data: [DONE]\n\n");
            if(response==="partial") res.end();
            if(response==="disconnect") res.destroy();
            if(response==="abort") cancel.abort();
        },async url=>{
            await assert.rejects(send(url,true,response==="stall"?60:1500,cancel.signal),check);
        });
        assert.equal(posts,1,response);
    }
});

test("blueprint cardinality and distinct IDs must match before creating media",()=>{
    const shots=Array.from({length:7},(_,i)=>({id:"S0"+(i+1)}));
    assert.equal(validPlannedSceneCount({shots},7),true);
    assert.equal(validPlannedSceneCount({scenes:shots},7),true);
    assert.equal(validPlannedSceneCount({shots:shots.slice(1)},7),false);
    assert.equal(validPlannedSceneCount({shots:[...shots,{id:"S08"}]},7),false);
    assert.equal(validPlannedSceneCount({shots:[...shots.slice(1),{id:"s07"}]},7),false);
});

test("Gate/QC wrapper propagates ambiguous transport failure without another submission",async()=>{
    for(const message of ["socket hang up","QC API HTTP 504","Muse chat stream ended before the full answer"]) {
        let posts=0;
        await assert.rejects(requestQcReport(async()=>{posts++;throw Error(message);},
            async()=>{},new AbortController().signal),{message});
        assert.equal(posts,1);
    }
});

test("six-shot pilot preserves explicit IDs and distinguishes malformed, missing and duplicate shots",()=>{
    const shots=Array.from({length:6},(_,i)=>({shot_id:" S0"+(i+1)+" "}));
    const bp=parsePlannedShots({shots}) as {shots:{id:string}[]};
    assert.deepEqual(bp.shots.map(s=>s.id),["S01","S02","S03","S04","S05","S06"]);
    assert.equal(validPlannedSceneCount(bp,6),true);
    assert.match(plannedSceneIssue(null,6)!,/JSON/);
    assert.match(plannedSceneIssue({},6)!,/shots/);
    assert.match(plannedSceneIssue({shots:shots.slice(1)},6)!,/5 cảnh/);
    assert.match(plannedSceneIssue(parsePlannedShots({shots:[{},...shots.slice(1)]}),6)!,/thứ 1/);
    assert.match(plannedSceneIssue(parsePlannedShots({shots:[{id:"s02"},...shots.slice(1)]}),6)!,/trùng mã/);
    assert.equal(validPlannedSceneCount(parsePlannedShots({scenes:[{scene_id:"S01"}]}),1),true);
    assert.equal(validPlannedSceneCount(parsePlannedShots({shots:[{shot_id:"S01",scene_id:"S02"}]}),1),false);
});

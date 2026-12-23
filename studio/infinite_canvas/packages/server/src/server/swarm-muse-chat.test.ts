import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { setTimeout as delay } from "node:timers/promises";
import test from "node:test";
import {createHash} from "node:crypto";
import {generateSwarmImage,expandStoryTemplate,plannedEpisodeIssue,requestQcReport,sceneReportPrompt,targetClipRetakes,selectedV52Media} from "./swarm-workflow.js";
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

test("stock and legacy V52 prompt carries the actual brief exactly once; reject invalid rewrites",()=>{
    const brief="Chiếc áo cuối mùa, chỉ xanh, một cửa bên phải.";
    for (const raw of ["{{title}}: {{brief}}","{{title}}"]) {
        const prompt=expandStoryTemplate(raw,{title:"Tập 1",brief});
        assert.equal(prompt.split(brief).length,2);
    }
    const shots=Array.from({length:6},(_,i)=>({id:"S0"+(i+1),dur:7,
        prop_continuity:[{id:"tray",before:"left",after:"left"}]}));
    const bp={shots,target_duration_sec:42};
    assert.equal(plannedEpisodeIssue(bp,6),undefined);
    assert.match(plannedEpisodeIssue({...bp,target_duration_sec:50},6)!,/Thời lượng/);
    assert.match(plannedEpisodeIssue({...bp,shots:shots.slice(1)},6)!,/5 cảnh/);
    const revised=structuredClone(bp);
    revised.shots[2].prop_continuity[0].before="right";
    assert.match(plannedEpisodeIssue(revised,6)!,/Đạo cụ/);
    assert.equal(plannedEpisodeIssue(bp,6),undefined);
});

const locks=["identity","wardrobe","placement","environment","props","action"];
const ids=["S01","S02","S03","S04","S05","S06"];
const keyed=()=>Object.fromEntries(locks.map(lock=>[lock,{status:"pass",evidence:"observed "+lock}]));
const reply=(checks:unknown)=>JSON.stringify({choices:[{message:{content:JSON.stringify({
    score:98,notes:"film",hard_fails:[],verdict:"PASS",redo_shots:[],
    scenes:ids.map(id=>({id,score:96,checks,findings:[]})),
})}}]});

test("six-scene Gate 1: lossless explicit check maps and complete example; no invented lock",async()=>{
    const prompt=sceneReportPrompt(ids,false);
    for(const key of locks) assert.ok(prompt.includes('"lock":"'+key+'"'));
    for(const id of ids) assert.ok(prompt.includes(id));
    let calls=0;
    const result=await requestQcReport(async()=>{calls++;return reply(keyed());},async()=>{},new AbortController().signal,ids,false,true);
    assert.equal(calls,1);
    assert.equal(result.scenes!.length,6);
    assert.deepEqual(result.scenes![3].checks,locks.map(lock=>({lock,...keyed()[lock]})));
});

test("malformed or contradictory checks remain blocked after one bounded correction",async()=>{
    const list=locks.map(lock=>({lock,...keyed()[lock]}));
    for (const checks of [undefined,{},true,"fixture-no-log",list.slice(0,5),
        [...list.slice(0,5),list[0]],{...keyed(),other:keyed().props},
        {...keyed(),props:{lock:"action",...keyed().props}},
        {...keyed(),props:{status:"pass",evidence:"   "}},
        {...keyed(),props:{status:"fail",evidence:"tray on wrong side"}}]) {
        let calls=0;
        await assert.rejects(requestQcReport(async correction=>{
            assert.doesNotMatch(correction,/fixture-no-log/);
            if(calls++) assert.match(correction,/6 đối tượng/);
            return reply(checks);
        },async msg=>{assert.doesNotMatch(msg,/fixture-no-log/);},new AbortController().signal,ids,false,true),/Chưa thể duyệt/);
        assert.equal(calls,2);
    }
});

test("Gate 2 distinguishes clip problems from post-only audio/timeline",()=>{
    const block=(category:string)=>({severity:"blocking",category});
    assert.deepEqual(targetClipRetakes([{id:"S01",findings:[block("audio")]},
        {id:"S02",findings:[block("timeline"),block("transition")]},
        {id:"S05",findings:[block("prop_state")]},{id:"S06",findings:[block("source_continuity")]}]),["S05","S06"]);
});

test("V52 pins explicit V2 roles, profile and duration before requesting media",()=>{
    assert.deepEqual(selectedV52Media(),{image:"muse-image",video:"muse-video",profile:"balanced"});
    assert.throws(()=>selectedV52Media({director:{model:"muse-video-2.0"}}),/đúng/);
    assert.throws(()=>selectedV52Media({producer:{model:"muse-video-2"}}),/đúng/);
    const settings={director:{model:"muse-image-2.0"},producer:{model:"muse-video-2.0",shotProfile:"economy" as const}};
    assert.deepEqual(selectedV52Media(settings),{image:"muse-image-2.0",video:"muse-video-2.0",profile:"economy"});
    for(const dur of [3,4,10,15,20,30,31,12.5]) {
        const bp={shots:[{id:"A",dur},{id:"B",dur:20},{id:"C",dur:15}]};
        assert.equal(Boolean(plannedEpisodeIssue(bp,3,true)),dur<4 || dur>30 || !Number.isInteger(dur));
    }
});

test("V52 V2 master accepts only exact Router artifact and matching hash; no post on resume",async()=>{
    const image=Buffer.concat([Buffer.from("89504e470d0a1a0a","hex"),Buffer.alloc(150)]);
    const model="muse-image-2.0";
    const sha256=createHash("sha256").update(image).digest("hex");
    let mismatch=false;
    const requests:string[]=[];
    await withServer(async(req,res)=>{
        requests.push(req.method+" "+req.url);
        if(req.url==="/v1/jobs/active/result"){assert.equal(req.headers.authorization,"Bearer fixture");res.end(image);return;}
        if(req.url!=="/v1/images/generations/active"){res.writeHead(400).end();return;}
        res.end(JSON.stringify({status:"succeeded",id:"active",requested_model:model,actual_model:model,verification:"verified",
            reference_receipts:[],output_check:{artifact_id:"img_original.png",size:image.length,sha256:mismatch?"a".repeat(64):sha256},
            result:{data:[{url:"/v1/jobs/active/result"}]}}));
    },async url=>{
        const saved:unknown[]=[];
        const run=()=>generateSwarmImage({baseUrl:new URL(url).origin,apiKey:"fixture"},
            {model},new AbortController().signal,{key:"same",taskId:"active",status:"submitted"},
            async p=>{saved.push(p);});
        assert.equal((await run()).data?.[0].b64_json,image.toString("base64"));
        mismatch=true;
        await assert.rejects(run(),/không khớp/);
        assert.equal(saved.length,1);
    });
    assert.deepEqual(requests,Array(2).fill(["GET /v1/images/generations/active","GET /v1/jobs/active/result"]).flat());
});

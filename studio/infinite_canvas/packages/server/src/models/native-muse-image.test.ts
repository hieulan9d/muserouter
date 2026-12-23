import {strict as assert} from "node:assert";
import {createServer} from "node:http";
import {createHash,createHmac} from "node:crypto";
import {once} from "node:events";
import {mkdtemp,mkdir,writeFile,rm} from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import {readSceneRecoveries} from "../server/swarm-workflow.js";
import {setTimeout as delay} from "node:timers/promises";
import test from "node:test";
import {builtinCallScripts} from "@infinite-canvas/model-runtime/call-scripts/builtin";
import type {ModelChannel} from "@infinite-canvas/shared/channels";
import type {LocalModelRequest,ModelTask} from "@infinite-canvas/shared/model-http";
import type {FsStorage} from "../storage/fs-storage.js";
import {ModelTasks} from "./tasks.js";
import {imageIntentKey,lookupNativeMuseImage,lookupNativeMuseMedia,mediaIntentKey,NativeRecoveryError} from "./native-muse-image.js";

const call: LocalModelRequest["call"]={
    groupId:"fixture-group",model:"muse-image",scriptId:"muse-image",
    script:builtinCallScripts.find(s=>s.id==="muse-image")!.source,systemPrompt:"",reasoningEffort:"auto",
};
const request:LocalModelRequest={action:"image",call,prompt:"one pilot frame",options:{size:"9:16"},
    images:[{collection:"images",key:"test-reference"}]};
const originalKey="fixture-secret-not-for-storage";

class Memory {
    channels:ModelChannel[]=[];
    records=new Map<string,unknown>();
    assets=new Map<string,Buffer>();
    async list(collection:string) { assert.equal(collection,"task"); return [...this.records.entries()].map(([key,value])=>({key,value:structuredClone(value)})); }
    async read(collection:string,key:string) {
        if(collection==="privateChannels") return {value:structuredClone(this.channels)};
        if(collection!=="task") return undefined;
        const value=this.records.get(key);
        return value?{value:structuredClone(value)}:undefined;
    }
    async save(collection:string,key:string,value:unknown) {assert.equal(collection,"task");this.records.set(key,structuredClone(value));}
    async openAsset() {return {mime:"image/png",handle:{readFile:async()=>Buffer.from("test-reference-contents"),close:async()=>{}}};}
    async saveAsset(_collection:string,key:string,stream:AsyncIterable<Buffer>) {
        const chunks=[];for await(const bytes of stream) chunks.push(bytes);this.assets.set(key,Buffer.concat(chunks));
    }
}

async function taskState(tasks:ModelTasks,id:string,status:ModelTask["status"]) {
    const timeout=AbortSignal.timeout(10000);
    for(;;) {
        timeout.throwIfAborted();
        const state=await tasks.read(id,undefined,timeout);
        if(state.status===status) return state;
        if(state.status==="failed") throw Error(state.code+": "+state.message);
        await delay(20,undefined,{signal:timeout});
    }
}

test("lost multipart submit is persisted before POST; 404 pauses, recovering after restart never resubmits",async()=>{
    const storage=new Memory();
    let posts=0,lookups=0,acceptLookup=false,finished=false,key="";
    let check:unknown;
    const router=createServer(async (req,res)=>{
        try {
            if(req.method==="POST" && req.url==="/v1/images/edits") {
                posts++;
                assert.equal(req.headers.authorization,"Bearer "+originalKey);
                key=String(req.headers["idempotency-key"]);
                assert.equal(key,imageIntentKey("studio-s04"));
                const record=storage.records.get("studio-s04") as {image?:{routerKey:string}};
                assert.equal(record.image?.routerKey,key);
                const bytes=[]; for await(const chunk of req) bytes.push(chunk);
                const form=Buffer.concat(bytes).toString("utf8");
                assert.match(form,/name="async"[\s\S]*true/);
                assert.match(form,/name="image"; filename="ref.png"/);
                req.socket.destroy(); // Fully accepted upstream, response lost.
                return;
            }
            if(req.method==="GET" && req.url==="/v1/images/generations/by-key/current") {
                lookups++;
                assert.equal(req.headers.authorization,"Bearer "+originalKey);
                assert.equal(req.headers["idempotency-key"],key);
                res.setHeader("Content-Type","application/json");
                if(!acceptLookup){res.statusCode=404;res.end("{}");return;}
                if(!finished){res.end(JSON.stringify({id:"task_held",object:"image.task",status:"running"}));return;}
                res.end(JSON.stringify({id:"task_held",object:"image.task",status:"succeeded",
                    result:{data:[{url:"/v1/media/accepted.png"}]}}));
                return;
            }
            if(req.method==="GET" && req.url==="/v1/media/accepted.png") {
                assert.equal(req.headers.authorization,undefined);
                res.setHeader("Content-Type","image/png");
                res.end(Buffer.from("completed-original-image"));return;
            }
            res.statusCode=500;res.end();
        } catch(error) {check=error;res.statusCode=500;res.end();}
    });
    router.listen(0,"127.0.0.1");await once(router,"listening");
    const port=(router.address() as {port:number}).port;
    storage.channels=[{id:"native",name:"Router",baseUrl:"http://127.0.0.1:"+port,groups:[
        {id:"fixture-group",name:"Native",apiKey:originalKey,models:[{name:"muse-image",capability:"image",scriptId:"muse-image"}]},
    ]}];
    let tasks=new ModelTasks(storage as unknown as FsStorage);
    try {
        await tasks.submit("studio-s04",request);
        const paused=await taskState(tasks,"studio-s04","paused");
        assert.equal(paused.code,"MODEL_IMAGE_TASK_PAUSED");
        assert.equal(posts,1);assert.equal(lookups,1);
        assert.doesNotMatch(JSON.stringify(storage.records.get("studio-s04")),new RegExp(originalKey));
        await tasks.close();
        tasks=new ModelTasks(storage as unknown as FsStorage);
        storage.channels[0].groups[0].apiKey="changed-secret";
        await tasks.resume("studio-s04");
        const mismatch=await taskState(tasks,"studio-s04","paused");
        assert.equal(mismatch.code,"MODEL_IMAGE_CONNECTION_CHANGED");
        assert.equal(posts,1);assert.equal(lookups,1);
        storage.channels[0].groups[0].apiKey=originalKey;
        acceptLookup=true;
        await tasks.resume("studio-s04");
        const ready=AbortSignal.timeout(3000);
        while((storage.records.get("studio-s04") as {image:{upstreamId?:string}}).image.upstreamId!=="task_held")
            await delay(10,undefined,{signal:ready});
        await tasks.close(); // Running in the real worker, persisted native ID already known.
        tasks=new ModelTasks(storage as unknown as FsStorage);
        finished=true;
        const done=await taskState(tasks,"studio-s04","completed");
        assert.ok(Array.isArray(done.result));
        assert.equal(storage.assets.get(done.result[0].key)?.toString(),"completed-original-image");
        assert.equal(posts,1);assert.equal(lookups,3);
        assert.equal((storage.records.get("studio-s04") as {image:{upstreamId:string}}).image.upstreamId,"task_held");
        assert.ifError(check);
    } finally {
        await tasks.close();
        router.closeAllConnections();
        await new Promise<void>(done=>router.close(()=>done()));
    }
});

test("native async image never follows a cross-origin media URL or an id conflicting with receipt",async()=>{
    const intent={call,channelFingerprint:"verified",routerKey:imageIntentKey("abc"),upstreamId:"task_a"};
    const conn={baseUrl:"http://127.0.0.1:18610",apiKey:"fake"};
    const signal=AbortSignal.timeout(3000);
    const reply=(id:string,url:string)=>async()=>({status:200,data:{id,object:"image.task",status:"succeeded",result:{data:[{url}]}}});
    await assert.rejects(()=>lookupNativeMuseImage(conn,intent,signal,reply("task_b","/v1/media/foo.jpg")),/mã tác vụ đã lưu/);
    await assert.rejects(()=>lookupNativeMuseImage(conn,intent,signal,reply("task_a","https://foreign.invalid/v1/media/foo.jpg")),/không thuộc Router/);
});

test("unknown video persists typed recovery and reconciles in background after restart, one POST", async()=>{
    const storage=new Memory();
    const videoCall={...call,model:"muse-video",scriptId:"muse-video",
        script:builtinCallScripts.find(s=>s.id==="muse-video")!.source};
    let posts=0,reads=0,ready=false;
    let issue:unknown;
    const router=createServer(async(req,res)=>{
        try {
            if(req.method==="POST" && req.url==="/v1/videos") {
                posts++;
                assert.equal(req.headers["idempotency-key"],mediaIntentKey("studio-video-03","video"));
                const record=storage.records.get("studio-video-03") as {nativeVideo?:{routerKey:string}};
                assert.equal(record.nativeVideo?.routerKey,req.headers["idempotency-key"]);
                const bytes=[]; for await(const chunk of req) bytes.push(chunk);
                const body=JSON.parse(Buffer.concat(bytes).toString("utf8"));
                assert.equal(body.duration,7);assert.equal(body.model,"muse-video");
                assert.match(body.image,/^data:image/);
                req.socket.destroy();return; // Accepted, response lost.
            }
            if(req.method==="GET" && req.url==="/v1/videos/by-key/current") {
                reads++;
                assert.equal(req.headers["idempotency-key"],mediaIntentKey("studio-video-03","video"));
                assert.equal(req.headers.authorization,"Bearer "+originalKey);
                res.setHeader("Content-Type","application/json");
                if(reads===1){res.statusCode=404;res.end("{}");return;}
                if(!ready){
                    res.end(JSON.stringify({id:"task_vid03",object:"video",status:"failed",progress:30,
                        execution:{state:"paused_unknown",attempt:1,delayMs:20,queuePosition:2},
                        error:{category:"network",acceptance:"unknown",retryable:false}}));
                    return;
                }
                res.end(JSON.stringify({id:"task_vid03",object:"video",status:"succeeded",
                    result:{url:"/v1/media/video03.mp4"}}));
                return;
            }
            if(req.method==="GET" && req.url==="/v1/media/video03.mp4"){
                res.setHeader("Content-Type","video/mp4");res.end("recovered-video");return;
            }
            res.statusCode=500;res.end();
        } catch(error) {issue=error;res.statusCode=500;res.end();}
    });
    router.listen(0,"127.0.0.1");await once(router,"listening");
    const port=(router.address() as {port:number}).port;
    storage.channels=[{id:"native",name:"Router",baseUrl:"http://127.0.0.1:"+port,groups:[
        {id:"fixture-group",name:"Native",apiKey:originalKey,models:[{name:"muse-video",capability:"video",scriptId:"muse-video"}]},
    ]}];
    let tasks=new ModelTasks(storage as unknown as FsStorage);
    try{
        await tasks.submit("studio-video-03",{...request,action:"video",call:videoCall,options:{seconds:7,size:"9:16"}});
        const paused=await taskState(tasks,"studio-video-03","paused");
        assert.equal(paused.recovery?.acceptance,"unknown");assert.equal(posts,1);
        await tasks.close();
        tasks=new ModelTasks(storage as unknown as FsStorage,30);
        const limit=AbortSignal.timeout(4000);
        for(;;){
            const current=await tasks.read("studio-video-03",undefined,limit);
            if(current.recovery?.category==="network"){
                assert.equal(current.status,"paused");
                assert.equal(current.recovery.phase,"paused_unknown");
                assert.equal(current.recovery.queuePosition,2);
                assert.equal(current.recovery.attempt,1);
                assert.equal(current.recovery.acceptance,"unknown");
                break;
            }
            await delay(10,undefined,{signal:limit});
        }
        ready=true;
        const result=await taskState(tasks,"studio-video-03","completed");
        assert.ok(result.result && typeof result.result==="object" && "key" in result.result);
        assert.equal(storage.assets.get(result.result.key)?.toString(),"recovered-video");
        assert.equal(result.recovery?.phase,"completed");
        assert.equal(posts,1);assert.ok(reads>=3);
        assert.ifError(issue);
    } finally {
        await tasks.close();
        router.closeAllConnections();await new Promise<void>(done=>router.close(()=>done()));
    }
});

test("verified content classification is terminal; old video with no exact key has no adopted result", async()=>{
    const intent={call,kind:"video" as const,channelFingerprint:"verified",routerKey:mediaIntentKey("abc","video")};
    const conn={baseUrl:"http://127.0.0.1:18610",apiKey:"fake"};
    const signal=AbortSignal.timeout(3000);
    await assert.rejects(()=>lookupNativeMuseMedia(conn,intent,signal,async()=>({status:200,data:{
        id:"t_scope",object:"video",status:"failed",error:{category:"content",acceptance:"confirmed",retryable:false},
    }})), (error:unknown)=>error instanceof NativeRecoveryError && error.code==="MODEL_TASK_FAILED" &&
        error.recovery.category==="content" && error.recovery.acceptance==="confirmed");
    await assert.rejects(()=>lookupNativeMuseMedia(conn,intent,signal,async()=>({status:404,data:{}})),
        (error:unknown)=>error instanceof NativeRecoveryError && error.recovery.acceptance==="unknown");
});

test("recovery inventory restores staged unknown status, not stale or foreign scene rows", async()=>{
    const root=await mkdtemp(path.join(os.tmpdir(),"dot-scoped-scene-recovery-"));
    try {
        const dest=path.join(root,"versions","gate2-abc","revised","03_production");
        await mkdir(dest,{recursive:true});
        await mkdir(path.join(dest,"clips_raw"),{recursive:true});
        const verified=path.join(dest,"clips_raw","S07_muse_raw.mp4");
        await writeFile(verified,"verified bytes");
        await writeFile(verified+".scene.json",JSON.stringify({status:"artifact_ready",
            sha256:createHash("sha256").update("verified bytes").digest("hex")}));
        const scope="351d2bdc-287c-42e4-bd44-219975aad230";
        const digest=(value:string)=>createHash("sha256").update(value).digest("hex");
        const credentialScope=createHmac("sha256","fixture").update(scope).digest("hex");
        const endpointHash=digest("http://127.0.0.1:18610/v1");
        const lineage=digest(JSON.stringify(["video","episode_S09",scope,credentialScope,endpointHash]));
        await mkdir(path.join(path.dirname(dest),"01_blueprint"));
        await writeFile(path.join(path.dirname(dest),"01_blueprint","episode_blueprint.json"),JSON.stringify({episode_id:"episode"}));
        const exact=path.join(dest,"clips_raw","S09_muse_raw.mp4");
        await writeFile(exact,"exact generation");
        await writeFile(exact+".scene.json",JSON.stringify({status:"artifact_ready",scene:"episode_S09",requestKey:scope,
            credentialScope,endpointHash,sha256:digest("exact generation")}));
        await writeFile(path.join(dest,"stage2_media_state.json"),JSON.stringify({stage:2,scenes:{
            S06:{status:"paused_unknown",acceptance:"unknown",category:"service",taskId:"not-for-public-output"},
            S07:{status:"ready"}, S08:{status:"ready"}, S09:{status:"ready"}, foreign:{status:"paused_unknown",acceptance:"unknown",category:"account"},
        }}));
        const rows=await readSceneRecoveries(root,{
            videoRepair:{stage:"gate2-abc",step:"step_produce",targets:["S06","S07"],ready:false},
            sceneRecovery:[{stage:2,scene:"S07",status:"paused_unknown",acceptance:"unknown",category:"network"},
                {stage:2,scene:"S08",status:"paused_unknown",acceptance:"unknown",category:"network"},
                {stage:2,scene:"S09",status:"paused_unknown",acceptance:"unknown",category:"network",lineage}],
        },["S06","S07","S08","S09"]);
        assert.deepEqual(rows.sort((a,b)=>a.scene.localeCompare(b.scene)),
            [{stage:2,scene:"S06",status:"paused_unknown",acceptance:"unknown",category:"provider"},
             {stage:2,scene:"S07",status:"paused_unknown",acceptance:"unknown",category:"network"},
             {stage:2,scene:"S08",status:"paused_unknown",acceptance:"unknown",category:"network"}]);
    } finally {await rm(root,{recursive:true,force:true});}
});

test("legacy failed codes and cancelled are unknown unless trusted proof is explicit",async()=>{
    const intent={call,channelFingerprint:"verified",routerKey:mediaIntentKey("legacy","image")};
    const conn={baseUrl:"http://127.0.0.1:18610",apiKey:"fixture"};
    const signal=AbortSignal.timeout(3000);
    for(const [status,code] of [["failed","media_submission_unknown"],["failed","image_partial"],["failed","interrupted"],["cancelled",""],["interrupted",""]]) {
        const answer=await lookupNativeMuseMedia(conn,intent,signal,async()=>({status:200,data:{
            id:"legacy-task",object:"image.task",status,error:{code},
        }}));
        assert.ok("pending" in answer && answer.pending);
        assert.equal(answer.recovery.phase,"paused_unknown");
        assert.equal(answer.recovery.acceptance,"unknown");
    }
    await assert.rejects(()=>lookupNativeMuseMedia(conn,intent,signal,async()=>({status:200,data:{
        id:"legacy-task",object:"image.task",status:"failed",error:{code:"image_partial",acceptance:"not_created"},
    }})),(error:unknown)=>error instanceof NativeRecoveryError &&
        error.recovery.phase==="failed" && error.recovery.acceptance==="not_created");
});

test("V2 native Create: persisted image hold excludes duplicate across restart/Canvas; only verified artifact releases claim", async () => {
    const storage = new Memory();
    const model = "muse-image-2.0";
    const input = { ...request, call: { ...call, model }, options: { size: "9:16", count: 1 } };
    const sha = (value: string) => createHash("sha256").update(value).digest("hex");
    const target = { page: "image" as const, recordId: "image-a" };
    let stage = 0, posts = 0, reads = 0, downloads = 0, issue: unknown;
    const image = "fixture-pixels";
    const router = createServer(async (req, res) => {
        try {
            res.setHeader("Content-Type", "application/json");
            if (req.url === "/v1/models" && req.method === "GET") {
                res.end(JSON.stringify({ data: [{ id: model, available: true, verification: "verified" }] }));
                return;
            }
            if (req.url === "/v1/images/generations" && req.method === "POST") {
                posts++;
                assert.equal(req.headers["idempotency-key"], imageIntentKey("first"));
                const record = storage.records.get("first") as { image: { v2: { inputDigest: string; references: unknown[] } } };
                assert.match(record.image.v2.inputDigest, /^[a-f0-9]{64}$/);
                const bytes = [];
                for await (const chunk of req) bytes.push(chunk);
                const body = JSON.parse(Buffer.concat(bytes).toString("utf8"));
                assert.equal(body.async, true);
                assert.equal(body.n, 1);
                assert.equal(body.reference_images[0].role, "reference");
                req.socket.destroy();
                return;
            }
            if (req.url === "/v1/images/generations/by-key/current" && req.method === "GET") {
                reads++;
                assert.equal(req.headers["idempotency-key"], imageIntentKey("first"));
                if (!stage) { res.statusCode = 404; res.end("{}"); return; }
                res.end(JSON.stringify({
                    id: "router_a", object: "image.task", status: "succeeded", model,
                    actual_model: model, requested_model: model, verification: "verified",
                    reference_receipts: [{ kind: "image", order: 0, role: "reference", id: "a", sha256: sha("test-reference-contents") }],
                    output_check: { artifact_id: "frame.png", sha256: sha(image), size: image.length, width: 900, height: 1600, mime: "image/png" },
                    result: { data: [{ url: "/v1/media/frame.png" }] },
                }));
                return;
            }
            if (req.url === "/v1/media/frame.png" && req.method === "GET") {
                downloads++;
                assert.equal(req.headers.authorization, undefined);
                res.setHeader("Content-Type", "image/png");
                res.end(stage === 1 ? image.toUpperCase() : image);
                return;
            }
            throw new Error("unexpected network request");
        } catch (error) { issue = error; res.statusCode = 500; res.end("{}"); }
    });
    router.listen(0, "127.0.0.1");
    await once(router, "listening");
    storage.channels = [{ id: "fixture", name: "Router", baseUrl: "http://127.0.0.1:" + (router.address() as { port: number }).port,
        groups: [{ id: "fixture-group", name: "Native", apiKey: originalKey, models: [{ name: model, capability: "image", scriptId: "muse-image" }] }] }];
    let tasks = new ModelTasks(storage as unknown as FsStorage, 60_000);
    try {
        await tasks.submit("first", input, target);
        const held = await taskState(tasks, "first", "paused");
        assert.equal(held.recovery?.acceptance, "unknown");
        assert.deepEqual([posts, reads], [1, 1]);
        await tasks.close();
        tasks = new ModelTasks(storage as unknown as FsStorage, 60_000);
        await tasks.submit("second", { ...input, images: [{ collection: "images", key: "renamed-copy" }] },
            { page: "canvas", projectId: "test", nodeId: "node-b" });
        assert.equal((await taskState(tasks, "second", "failed")).code, "MODEL_TASK_CONFLICT");
        assert.deepEqual([posts, reads], [1, 1]);
        stage = 1;
        await tasks.resume("first");
        await taskState(tasks, "first", "paused");
        assert.equal(storage.assets.size, 0);
        stage = 2;
        await tasks.resume("first");
        const completed = await taskState(tasks, "first", "completed");
        assert.equal(completed.recovery?.media?.output?.sha256, sha(image));
        assert.ok(Array.isArray(completed.result));
        assert.equal(storage.assets.get(completed.result[0].key)?.toString(), image);
        assert.deepEqual([posts, reads, downloads], [1, 3, 2]);
        assert.doesNotMatch(JSON.stringify([...storage.records.values()]), new RegExp(originalKey + "|data:image/png;base64,"));
        assert.ifError(issue);
    } finally {
        await tasks.close();
        router.closeAllConnections();
        await new Promise<void>(resolve => router.close(() => resolve()));
    }
});

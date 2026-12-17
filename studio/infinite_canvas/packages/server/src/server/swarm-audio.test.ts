import assert from "node:assert/strict";
import {once} from "node:events";
import {createHash} from "node:crypto";
import {mkdtemp,mkdir,writeFile,readFile,rm} from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import express from "express";
import {sealV52Links} from "./swarm-audio.js";
import {mountSwarmWorkflow} from "./swarm-workflow.js";
import type {FsStorage} from "../storage/fs-storage.js";

test("V52 HTTP: local originals survive reopening; stale updates, wrong bytes and paths rejected",async()=>{
    const directory=await mkdtemp(path.join(os.tmpdir(),"swarm-mix-"));
    const project=path.join(directory,"swarms","audio-fixture");
    await mkdir(project,{recursive:true});
    await writeFile(path.join(project,"workflow.json"),JSON.stringify({id:"nam-drama-muse-v52"}));
    const app=express();
    app.use(express.json());
    mountSwarmWorkflow(app,{directory} as FsStorage);
    const server=app.listen(0,"127.0.0.1");
    await once(server,"listening");
    try{
        const address=server.address();
        assert.ok(address && typeof address!=="string");
        const root="http://127.0.0.1:"+address.port+"/api/swarm/projects/audio-fixture/";
        const mix=root+"v52-audio";
        const post=(url:string,payload:unknown)=>fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
        const empty=await (await fetch(mix)).json();
        assert.equal(empty.profile.mode,"hybrid");
        const wav=Buffer.alloc(1644);
        wav.write("RIFF");wav.writeUInt32LE(wav.length-8,4);wav.write("WAVEfmt ",8);
        wav.writeUInt32LE(16,16);wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);
        wav.writeUInt32LE(8000,24);wav.writeUInt32LE(16000,28);wav.writeUInt16LE(2,32);
        wav.writeUInt16LE(16,34);wav.write("data",36);wav.writeUInt32LE(1600,40);
        const sha256=createHash("sha256").update(wav).digest("hex");
        const filename="mix_"+sha256+".wav";
        const source={filename,dataUrl:"data:audio/wav;base64,"+wav.toString("base64")};
        assert.equal((await post(root+"inputs",source)).status,201);
        assert.equal((await post(root+"inputs",{...source,dataUrl:"ZmFrZQ=="})).status,400);
        const profile={...empty.profile,show_cta:false,tracks:[{kind:"music",sha256,db:-15,offset_sec:0}],
            library:[{kind:"voice",character:"An",sha256,authorized:true}]};
        const request={...empty,profile};
        const saved=await post(mix,request);
        assert.equal(saved.status,200);
        const current=await saved.json();
        assert.notEqual(current.revision,empty.revision);
        assert.deepEqual((await (await fetch(mix)).json()).profile,profile);
        assert.equal((await post(mix,request)).status,400);
        for(const bad of [{mode:"muse"},{tracks:[{...profile.tracks[0],path:"../other.wav"}]},
            {tracks:[...profile.tracks,...profile.tracks]},{library:[{...profile.library[0],authorized:false}]}]){
            assert.equal((await post(mix,{...current,profile:{...profile,...bad}})).status,400);
        }
        assert.deepEqual(await readFile(path.join(project,"inputs",filename)),wav);
        assert.deepEqual(await (await fetch(mix)).json(),current);
    }finally{
        server.close();server.closeAllConnections();await once(server,"close");
        await rm(directory,{recursive:true,force:true});
    }
});

test("V52 Continuation snapshot requires same-project approved clip, six locks and byte evidence",async()=>{
    const project=await mkdtemp(path.join(os.tmpdir(),"swarm-continuation-"));
    const rel="03_production/clips_raw/S01_muse_raw.mp4";
    const prior=path.join(project,"runs","run_previous");
    const shot=Buffer.from("fixture clip bytes; not an actual provider");
    const frame=Buffer.from("fixture frame bytes");
    const sha=(data:Buffer)=>createHash("sha256").update(data).digest("hex");
    const version=sha(shot), imageSha=sha(frame);
    const keys=["identity","wardrobe","placement","environment","props","action"];
    const snapshot=path.join(project,"temp");
    const mk=async(file:string,data:unknown)=>{
        await mkdir(path.dirname(file),{recursive:true});
        await writeFile(file,Buffer.isBuffer(data)?data:JSON.stringify(data));
    };
    const report=path.join(prior,"04_qc_reports");
    const row={id:"S01",status:"locked",videoPath:rel,version,videoSha256:version,sourceSha256:imageSha,
        checks:keys.map(lock=>({lock,status:"pass",evidence:"synthetic observation"}))};
    const input={role:"first_frame",sha256:imageSha};
    const receipt={status:"artifact_ready",taskId:"router_fixture",sha256:version,imageSha256:imageSha,
        v2Inputs:[input],v2Proof:{verification:"verified",model:"muse-video-2.0",sha256:version,taskId:"router_fixture",
        receipts:[{...input,kind:"image",id:"file_fixture",order:0}]}};
    try{
        await mk(path.join(snapshot,"inputs","v52-audio.json"),{schemaVersion:1,show_cta:true,mode:"hybrid",
            tracks:[],shot_modes:[{scene:"S03",mode:"continuation",previous:{runId:"run_previous",scene:"S01"}}]});
        await mk(path.join(prior,rel),shot);
        await mk(path.join(prior,rel+".scene.json"),receipt);
        await mk(path.join(prior,"02_keyframes/kf_S01.jpg"),frame);
        await mk(path.join(report,"scene_video_qc.json"),{scenes:[row]});
        await mk(path.join(report,"gate2_score.json"),{verdict:"FAIL",score:98,hard_fails:[]});
        await assert.rejects(sealV52Links(project,snapshot),/Gate 2 PASS/);
        await mk(path.join(report,"gate2_score.json"),{verdict:"PASS",score:98,hard_fails:[]});
        await mk(path.join(report,"scene_video_qc.json"),{scenes:[{...row,checks:[]} ]});
        await assert.rejects(sealV52Links(project,snapshot),/Gate 2 PASS/);
        await mk(path.join(report,"scene_video_qc.json"),{scenes:[row]});
        await mk(path.join(prior,rel),Buffer.from("changed"));
        await assert.rejects(sealV52Links(project,snapshot),/đã thay đổi/);
        await mk(path.join(prior,rel),shot);
        await sealV52Links(project,snapshot);
        assert.deepEqual(await readFile(path.join(snapshot,"v52-links","S03.mp4")),shot);
        const links=JSON.parse(await readFile(path.join(snapshot,"v52-links","links.json"),"utf8"));
        assert.equal(links.S03.taskId,"router_fixture");
        assert.equal(links.S03.sha256,version);
        assert.deepEqual(await readFile(path.join(prior,rel)),shot);
    }finally{await rm(project,{recursive:true,force:true});}
});

import {createHash,createHmac} from "node:crypto";
import {strict as assert} from "node:assert";
import {mkdir,mkdtemp,readdir,readFile,rm,writeFile} from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {createServer} from "node:http";
import {once} from "node:events";
import {chooseScene,sceneChange} from "./swarm-scenes.js";
import {stageKeyframeRepair,verifiedImageNeighbors} from "./swarm-workflow.js";
import {quarantineRecoveredMedia,readScopedReceipt,reconcileScopedReceipt,verifyReceiptConnection} from "./swarm-recovery-actions.js";

const apiKey="not-a-real-api-key";
const apiBase="http://127.0.0.1:18610/v1";
const key="351d2bdc-287c-42e4-bd44-219975aad230";
const commandId="6dcf3d31-ef58-4ea7-9f86-36ca45b0ef0d";
const hashed=(value:string)=>createHash("sha256").update(value).digest("hex");
const receipt={scene:"episode_S04",status:"submission_unknown",taskId:"task_verified",
    requestKey:key,endpointHash:hashed(apiBase),credentialScope:createHmac("sha256",apiKey).update(key).digest("hex")};

test("read-only operator validates exact episode, original credential scope and positive Router result",async()=>{
    const root=await mkdtemp(path.join(os.tmpdir(),"dot-operator-test-"));
    try {
        const dir=path.join(root,"03_production","clips_raw");
        await mkdir(dir,{recursive:true});
        const file=path.join(dir,"S04_muse_raw.mp4.scene.json");
        await writeFile(file,JSON.stringify(receipt));
        assert.equal(await readScopedReceipt(root,"video","different","S04"),undefined);
        const saved=await readScopedReceipt(root,"video","episode","S04");
        assert.ok(saved);
        assert.ok(verifyReceiptConnection(saved,apiBase,apiKey));
        assert.equal(verifyReceiptConnection(saved,apiBase,"new-key"),false);
        assert.equal(verifyReceiptConnection(saved,apiBase+"/changed",apiKey),false);
        const seen:string[]=[];
        const observe=(status:number,body:unknown,adopt=false)=>reconcileScopedReceipt("video",saved,async()=>{
            seen.push("GET");return {status,body};
        },"http://127.0.0.1:18610",adopt?async(urls)=>{
            assert.deepEqual(urls,["http://127.0.0.1:18610/v1/media/a.mp4"]);
            return [{sha256:hashed("validated"),bytes:9,mime:"video/mp4"}];
        }:undefined);
        const missing=await observe(404,{});
        assert.equal(missing.status,"unknown");assert.equal(missing.canRegenerate,false);
        const legacy=await observe(200,{object:"video",id:receipt.taskId,status:"failed",error:{code:"media_submission_unknown"}});
        assert.equal(legacy.status,"unknown");
        const conflict=await observe(200,{object:"video",id:receipt.taskId,status:"failed",
            error:{code:"video_partial",acceptance:"not_created"}});
        assert.equal(conflict.status,"unknown");
        assert.equal(conflict.canRegenerate,false);
        const falseMatch=await observe(200,{object:"video",id:"different",status:"succeeded",result:{url:"/v1/media/a.mp4"}});
        assert.equal(falseMatch.status,"unknown");
        const noAsset=await observe(200,{object:"video",id:receipt.taskId,status:"succeeded"});
        assert.equal(noAsset.status,"provider_succeeded_pending_artifact");
        const confirmed=await observe(200,{object:"video",id:receipt.taskId,status:"failed",
            error:{acceptance:"not_created",category:"account"}});
        assert.equal(confirmed.status,"confirmed_not_created");assert.equal(confirmed.canRegenerate,true);
        const moderation=await observe(200,{object:"video",id:receipt.taskId,status:"failed",
            error:{acceptance:"confirmed",category:"content",code:"policy_refused"}});
        assert.equal(moderation.canRegenerate,false);
        const waiting=await observe(200,{object:"video",id:receipt.taskId,status:"succeeded",
            result:{url:"/v1/media/a.mp4"}});
        assert.equal(waiting.status,"provider_succeeded_pending_artifact");
        assert.equal(JSON.parse(await readFile(file,"utf8")).canReconcile,undefined);
        const success=await observe(200,{object:"video",id:receipt.taskId,status:"succeeded",
            result:{url:"/v1/media/a.mp4"}},true);
        assert.equal(success.status,"confirmed_success");assert.equal(success.canRegenerate,false);
        assert.ok(seen.every(method=>method==="GET"));
        const after=JSON.parse(await readFile(file,"utf8"));
        assert.equal(after.requestKey,key); assert.equal(after.taskId,receipt.taskId);assert.equal(after.canReconcile,true);
    } finally {await rm(root,{recursive:true,force:true});}
});

test("operator scope/confirmation is required; legacy chooseScene will not move an unresolved receipt",async()=>{
    const base={commandId,revision:1,scene:"S04"};
    assert.ok(!sceneChange.safeParse({...base,action:"reconcile"}).success);
    assert.ok(sceneChange.safeParse({...base,action:"reconcile",media:"video"}).success);
    assert.ok(!sceneChange.safeParse({...base,action:"regenerate",media:"video",reason:"not enough"}).success);
    assert.ok(!sceneChange.safeParse({...base,action:"skip",media:"image",confirmed:true}).success);
    assert.ok(sceneChange.safeParse({...base,action:"skip",media:"image",confirmed:true,reason:"manual review"}).success);
    const root=await mkdtemp(path.join(os.tmpdir(),"dot-legacy-retake-"));
    try{
        const clips=path.join(root,"03_production","clips_raw");
        const blueprint=path.join(root,"01_blueprint");
        await mkdir(clips,{recursive:true});await mkdir(blueprint,{recursive:true});
        await writeFile(path.join(root,"run.json"),"{}");
        await writeFile(path.join(blueprint,"episode_blueprint.json"),JSON.stringify({shots:[{id:"S04"}]}));
        const file=path.join(clips,"S04_muse_raw.mp4");
        await writeFile(file,"older original video");
        const action=sceneChange.parse({...base,action:"retake"});
        for(const status of ["submitting","submission_unknown","remote_submitted","remote_failed","needs_review"]){
            const old=JSON.stringify({...receipt,status});
            await writeFile(file+".scene.json",old);
            await assert.rejects(()=>chooseScene(root,action),/REMOTE_RESULT_UNSETTLED/);
            assert.equal(await readFile(file+".scene.json","utf8"),old);
            assert.equal(await readFile(file,"utf8"),"older original video");
        }
    }finally{await rm(root,{recursive:true,force:true});}
});

test("bounded authorized artifact download verifies and quarantines bytes, never follows redirect or adopts invalid data",async()=>{
    const root=await mkdtemp(path.join(os.tmpdir(),"dot-recovered-file-"));
    const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==","base64");
    let offscope=0;
    const server=createServer((req,res)=>{
        if(req.url==="/v1/media/a.png"){
            assert.equal(req.headers.authorization,"Bearer "+apiKey);
            res.setHeader("Content-Type","image/png");res.end(png);
        } else if(req.url==="/v1/media/invalid.png"){
            res.setHeader("Content-Type","image/png");res.end("invalid");
        } else if(req.url==="/v1/media/redirect.png"){
            res.statusCode=302;res.setHeader("Location","/unapproved");res.end();
        } else {offscope++;res.end();}
    });
    server.listen(0,"127.0.0.1");await once(server,"listening");
    const origin="http://127.0.0.1:"+(server.address() as {port:number}).port;
    try{
        const scope={file:"irrelevant",key,value:receipt,lineage:hashed("fixture"),archived:false};
        const fetchOriginal=(suffix:string)=>quarantineRecoveredMedia({runDir:root,kind:"image",receipt:scope,
            urls:[origin+"/v1/media/"+suffix],origin,apiKey,validate:async file=>assert.deepEqual(await readFile(file),png)});
        const result=await fetchOriginal("a.png");
        const hash=createHash("sha256").update(png).digest("hex");
        assert.deepEqual(result,[{mime:"image/png",sha256:hash,bytes:png.length}]);
        assert.deepEqual(await readFile(path.join(root,"04_qc_reports","operator-recovered",scope.lineage,"0-"+hash+".png")),png);
        await assert.rejects(()=>fetchOriginal("invalid.png"),/content does not match/);
        await assert.rejects(()=>fetchOriginal("redirect.png"));
        assert.equal(offscope,0);
        assert.equal((await readdir(path.join(root,"04_qc_reports","operator-recovered",scope.lineage))).length,1);
    }finally{
        server.closeAllConnections();await new Promise<void>(resolve=>server.close(()=>resolve()));
        await rm(root,{recursive:true,force:true});
    }
});

test("positively absent selected image stages without sheet only when every neighbor is verified; rollback keeps original absence",async()=>{
    const root=await mkdtemp(path.join(os.tmpdir(),"dot-absent-stage-"));
    try{
        const blueprint=path.join(root,"01_blueprint");
        const frames=path.join(root,"02_keyframes");
        await mkdir(blueprint);await mkdir(frames);
        const ids=["S01","S02","S03"];
        await writeFile(path.join(blueprint,"episode_blueprint.json"),JSON.stringify({shots:ids.map(id=>({id}))}));
        for(const id of ["S01","S03"]){
            const file=path.join(frames,"kf_"+id+".jpg");
            await writeFile(file,id+" protected frame");
            await writeFile(file+".references.json",JSON.stringify({scene:id,status:"attached",
                localQc:{status:"passed"},imageSha256:hashed(id+" protected frame")}));
        }
        assert.ok(await verifiedImageNeighbors(root,ids,"S02"));
        assert.equal(await verifiedImageNeighbors(root,ids,"S03"),false); // S02 missing would be a neighbor
        await assert.rejects(()=>stageKeyframeRepair(root,["S02"]));
        const staged=await stageKeyframeRepair(root,["S02"],undefined,root,"S02");
        assert.equal(await readFile(path.join(staged.staged,"02_keyframes","kf_S01.jpg"),"utf8"),"S01 protected frame");
        await writeFile(path.join(staged.staged,"02_keyframes","kf_S02.jpg"),"new candidate");
        await writeFile(path.join(staged.staged,"02_keyframes","Check_KFs.jpg"),"new sheet");
        await mkdir(path.join(path.dirname(staged.staged),"published.json")); // fail after files are copied
        await assert.rejects(()=>staged.publish());
        for(const name of ["kf_S02.jpg","Check_KFs.jpg"]) await assert.rejects(()=>readFile(path.join(frames,name)));
        assert.equal(await readFile(path.join(frames,"kf_S01.jpg"),"utf8"),"S01 protected frame");
        assert.equal(await readFile(path.join(frames,"kf_S03.jpg"),"utf8"),"S03 protected frame");
    }finally{await rm(root,{recursive:true,force:true});}
});

import {createReadStream,existsSync} from "node:fs";
import {createHash} from "node:crypto";
import {copyFile,mkdir,readFile,readdir,rename,stat} from "node:fs/promises";
import path from "node:path";
import {z} from "zod";
import {saveJson} from "./swarm-snapshot.js";

export const sceneChange=z.object({
    commandId:z.string().uuid(),revision:z.number().int().nonnegative(),
    scene:z.string().regex(/^[\w-]+$/),version:z.number().int().positive().optional(),
    action:z.enum(["select","retake","repair_image","repair_video","reconcile","regenerate","skip"]),
    media:z.enum(["image","video"]).optional(),
    confirmed:z.literal(true).optional(),
    reason:z.string().trim().min(1).max(1000).optional(),
    feedback:z.string().trim().max(5000).optional(),
}).superRefine((change,ctx)=>{
    if (["reconcile","regenerate","skip"].includes(change.action) && !change.media)
        ctx.addIssue({code:"custom",path:["media"],message:"Choose the exact scene media."});
    if (["regenerate","skip"].includes(change.action) && (!change.confirmed || !change.reason))
        ctx.addIssue({code:"custom",path:["confirmed"],message:"Confirmation and reason are required."});
    if((change.action==="repair_video" || change.action==="regenerate" && change.media==="video") && (change.feedback?.length??0)>4000)
        ctx.addIssue({code:"custom",path:["feedback"],message:"Video repair feedback is limited to 4000 characters."});
});
const related=["",".scene.json",".whisper.json"];
async function versions(dir:string){
    return (await readdir(dir).catch(()=>[])).filter(f=>/^v\d+$/i.test(f)).map(f=>Number(f.slice(1))).sort((a,b)=>a-b);
}
export async function listScenes(runDir:string){
    const prod=path.join(runDir,"03_production");
    const bp=path.join(runDir,"01_blueprint","episode_blueprint.json");
    if(!existsSync(bp))return [];
    const data=JSON.parse(await readFile(bp,"utf8"));
    return Promise.all((data.shots??[]).map(async(s:{id:string})=>{
        const id=z.string().regex(/^[\w-]+$/).parse(s.id);
        const file=path.join(prod,"clips_raw",id+"_muse_raw.mp4");
        const dir=path.join(runDir,"versions",id);
        const stored=await versions(dir);
        const selection=path.join(dir,"selected.json");
        const selected=existsSync(selection)?JSON.parse(await readFile(selection,"utf8")).version:stored.length+1;
        const state=existsSync(file+".scene.json")?JSON.parse(await readFile(file+".scene.json","utf8")):{};
        const bytes=(await stat(file).catch(()=>null))?.size??0;
        if(bytes && !stored.includes(selected))stored.push(selected);
        return {id,status:state.status??(bytes?"existing":"pending"),bytes,selected,versions:stored};
    }));
}

export async function chooseScene(runDir:string,change:z.infer<typeof sceneChange>){
    if (change.action!=="select" && change.action!=="retake") throw Error("UNSUPPORTED_SELECTION");
    const scene=(await listScenes(runDir)).find(s=>s.id===change.scene);
    if(!scene)throw new Error("SCENE_NOT_FOUND");
    const prod=path.join(runDir,"03_production");
    const dir=path.join(runDir,"versions",scene.id);
    const file=path.join(prod,"clips_raw",scene.id+"_muse_raw.mp4");
    const archive=path.join(dir,"v"+scene.selected);
    const saved=await versions(dir);
    if (change.action==="select" && (!change.version || !saved.includes(change.version)))throw new Error("VERSION_NOT_FOUND");
    const intent=await readFile(file+".scene.json","utf8").then(raw=>JSON.parse(raw)).catch(error=>{
        if ((error as NodeJS.ErrnoException).code==="ENOENT") return undefined;
        throw new Error("MEDIA_RECEIPT_UNVERIFIED");
    });
    if(intent) {
        if(intent.status!=="artifact_ready" || typeof intent.sha256!=="string" || !/^[a-f0-9]{64}$/.test(intent.sha256))
            throw new Error("REMOTE_RESULT_UNSETTLED");
        const digest=createHash("sha256");
        for await(const chunk of createReadStream(file)) digest.update(chunk);
        if(digest.digest("hex")!==intent.sha256) throw Error("MEDIA_RECEIPT_UNVERIFIED");
    }
    await mkdir(dir,{recursive:true});
    if(!existsSync(archive) && scene.bytes){
        const pending=path.join(dir,"save-"+change.commandId);
        await mkdir(pending,{recursive:true});
        for(const tail of related) if(existsSync(file+tail))await copyFile(file+tail,path.join(pending,"clip.mp4"+tail));
        await rename(pending,archive);
    }
    const history=path.join(dir,"history-"+change.commandId);
    await mkdir(history,{recursive:true});
    await copyFile(path.join(runDir,"run.json"),path.join(history,"run.json"));
    const version=change.action==="retake"?Math.max(0,...scene.versions)+1:change.version!;
    const src=path.join(dir,"v"+version,"clip.mp4");
    if(change.action==="select" && !(await stat(src)).size)throw new Error("EMPTY_VERSION");
    for(const tail of related){
        if(existsSync(file+tail))await rename(file+tail,path.join(history,"previous.mp4"+tail));
        if(change.action==="select" && existsSync(src+tail))await copyFile(src+tail,file+tail);
    }
    for(const name of ["qc_inspect","build_v52"]){
        const current=path.join(prod,name);
        if(existsSync(current))await rename(current,path.join(history,name));
    }
    for(const name of await readdir(prod)){
        if(/_final\.mp4$|^(production_summary|edit_plan|forensic_whisper)\.json$/i.test(name))
            await rename(path.join(prod,name),path.join(history,"original-"+name));
    }
    await saveJson(path.join(dir,"selected.json"),{version,commandId:change.commandId});
}

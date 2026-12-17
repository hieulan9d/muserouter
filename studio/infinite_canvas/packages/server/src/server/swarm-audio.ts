import {createHash} from "node:crypto";
import {lstat, mkdir, readFile, realpath, writeFile} from "node:fs/promises";
import path from "node:path";
import {z} from "zod";
import {saveJson} from "./swarm-snapshot.js";

const digest=z.string().regex(/^[0-9a-f]{64}$/);
const name=z.string().trim().min(1).max(120);
const sceneId=z.string().regex(/^[A-Za-z0-9_-]{1,80}$/);
const shotMode=z.object({scene:sceneId,mode:z.enum(["storyboard","direct","continuation","hybrid"]),
    previous:z.object({runId:z.string().regex(/^run_[a-z0-9_]{1,90}$/i),scene:sceneId}).strict().optional(),
}).strict().refine(row=>row.mode==="continuation"?!!row.previous:
    row.mode==="hybrid" || !row.previous,"Cảnh nối cần clip đã duyệt.");

const common={sha256:digest,offset_sec:z.number().min(0).max(120),db:z.number().min(-60).max(6)};
const track=z.discriminatedUnion("kind",[
    z.object({...common,kind:z.literal("music")}).strict(),
    z.object({...common,kind:z.literal("sfx"),scene:name}).strict(),
    z.object({...common,kind:z.literal("dialogue"),scene:name,character:name,line:z.string().min(1).max(1200)}).strict(),
]);
const schema=z.object({
    schemaVersion:z.literal(1),mode:z.enum(["hybrid","muse","recorded"]),show_cta:z.boolean(),
    tracks:z.array(track).max(48),
    // Only an explicit scene allowlist authorizes that reference to be sent.
    library:z.array(z.object({kind:z.enum(["voice","performance"]),character:name,sha256:digest,
        authorized:z.literal(true),scenes:z.array(sceneId).max(30).optional()}).strict()).max(24).default([]),
    shot_modes:z.array(shotMode).max(30).optional(),
}).strict().refine(p=>new Set((p.shot_modes??[]).map(s=>s.scene)).size===(p.shot_modes??[]).length,
    "Trùng cấu hình cảnh.")
  .refine(p=>p.library.every(row=>new Set(row.scenes??[]).size===(row.scenes??[]).length),
    "Cảnh gán cho mẫu bị trùng.")
  .refine(p=>p.mode!=="muse" || !p.tracks.length,"Chế độ Muse không dùng bản thu cục bộ.")
  .refine(p=>new Set(p.tracks.map(t=>JSON.stringify([t.kind,t.kind==="music"?"":t.scene,
      t.kind==="sfx"?t.offset_sec:0]))).size===p.tracks.length,"Trùng vị trí trên cùng đường âm thanh.");
const hash=(bytes:Buffer)=>createHash("sha256").update(bytes).digest("hex");

const missing=(e:unknown)=>{if ((e as NodeJS.ErrnoException).code==="ENOENT")return null; throw e;};
async function fileBytes(file:string,limit:number){
    const info=await lstat(file).catch(missing);
    if(!info)return null;
    if(!info.isFile() || info.size>limit)throw Error("Tệp không hợp lệ hoặc quá lớn.");
    return readFile(file);
}
function verifyType(bytes:Buffer,isVideo:boolean){
    if(isVideo){
        if(bytes.length<32 || bytes.toString("ascii",4,8)!=="ftyp")throw Error("Cần tệp MP4.");
    }else if(bytes.length<44 || bytes.toString("ascii",0,4)!=="RIFF" || bytes.toString("ascii",8,12)!=="WAVE" ||
        bytes.toString("ascii",12,16)!=="fmt " || bytes.readUInt16LE(20)!==1 ||
        ![1,2].includes(bytes.readUInt16LE(22)) || bytes.readUInt32LE(24)<8000 || bytes.readUInt32LE(24)>96000 ||
        ![8,16,24,32].includes(bytes.readUInt16LE(34)))throw Error("Cần WAV PCM đơn/kép, 8–96 kHz.");
}
const fileLimit=32*1024*1024;
const pending=new Set<string>();
export async function v52Audio(project:string,request?:unknown){
    const dir=path.join(project,"inputs");
    const file=path.join(dir,"v52-audio.json");
    if(pending.has(file))throw Error("Đang lưu hồ sơ. Hãy thử lại.");
    pending.add(file);
    try{
        const info=await lstat(dir).catch(missing);
        if(info && !info.isDirectory())throw Error("Thư mục inputs không hợp lệ.");
        const bytes=await fileBytes(file,128*1024);
        const revision=bytes?hash(bytes):"";
        if(request===undefined){
            const profile=schema.parse(bytes?JSON.parse(bytes.toString("utf8")):
                {schemaVersion:1,mode:"hybrid",show_cta:true,tracks:[]});
            return {profile,revision};
        }
        const data=z.object({profile:schema,revision:z.string().max(64)}).strict().parse(request);
        if(data.revision!==revision)throw Error("Hồ sơ đã thay đổi. Mở lại trước khi lưu.");
        if(Buffer.byteLength(JSON.stringify(data.profile,null,2))>128*1024)throw Error("Hồ sơ quá lớn.");
        let total=0;
        for(const item of [...data.profile.tracks,...data.profile.library]){
            const video=item.kind==="performance";
            const name="mix_"+item.sha256+(video?".mp4":".wav");
            const raw=await fileBytes(path.join(dir,name),fileLimit);
            if(!raw || hash(raw)!==item.sha256)throw Error("Thiếu tệp gốc hoặc SHA-256 đã thay đổi.");
            verifyType(raw,video);
            total+=raw.length;
            if(total>256*1024*1024)throw Error("Tổng tệp của hồ sơ vượt 256 MiB.");
        }
        await mkdir(dir,{recursive:true});
        await saveJson(file,data.profile);
        return {profile:data.profile,revision:hash(await readFile(file))};
    }finally{pending.delete(file);}
}

// SHA-named originals are immutable, including across conflicting uploads.
export async function saveMixSource(dir:string,filename:string,bytes:Buffer){
    if(!(await lstat(dir)).isDirectory() || bytes.length>fileLimit ||
        filename!=="mix_"+hash(bytes)+path.extname(filename))throw Error("Sai SHA-256 hoặc quá 32 MiB.");
    verifyType(bytes,filename.endsWith(".mp4"));
    const file=path.join(dir,filename);
    const existing=await fileBytes(file,fileLimit);
    if(!existing)await writeFile(file,bytes,{flag:"wx"});
    else if(!bytes.equals(existing))throw Error("Không ghi đè bản gốc.");
}


// Copy only same-project, approved V2 media into a new sealed snapshot. A
// saved job or output is insufficient, even if Router has verified its bytes.
export async function sealV52Links(project:string,snapshot:string) {
    const {profile}=await v52Audio(snapshot);
    const pending=(profile.shot_modes??[]).filter(row=>row.previous);
    if(!pending.length)return;
    const resolvedProject=await realpath(project);
    const dir=path.join(snapshot,"v52-links");
    await mkdir(dir,{recursive:true});
    const links:Record<string,{sha256:string;scene:string;runId:string;taskId:string}>={};
    for(const row of pending){
        const prior=row.previous!;
        const run=path.join(resolvedProject,"runs",prior.runId);
        const exact=async (rel:string,limit=1024*1024)=>{
            const file=path.join(run,rel);
            if(path.relative(resolvedProject,await realpath(file))!==path.relative(resolvedProject,file))
                throw Error("Clip nối không nằm trong dự án gốc.");
            const bytes=await fileBytes(file,limit);
            if(!bytes)throw Error("Thiếu biên nhận clip nối.");
            return bytes;
        };
        const gate=JSON.parse((await exact("04_qc_reports/gate2_score.json")).toString("utf8"));
        const rows=JSON.parse((await exact("04_qc_reports/scene_video_qc.json")).toString("utf8"));
        const matches=(rows?.scenes??[]).filter((scene:{id?:string})=>scene.id===prior.scene);
        const stem="03_production/clips_raw/"+prior.scene+"_muse_raw.mp4";
        const receipt=JSON.parse((await exact(stem+".scene.json")).toString("utf8"));
        const approved=matches[0], proof=receipt.v2Proof;
        const locks=approved?.checks;
        const required=new Set(["identity","wardrobe","placement","environment","props","action"]);
        const proven=Array.isArray(locks) && locks.length===required.size &&
            locks.every(lock=>required.delete(lock?.lock) && ["pass","not_applicable"].includes(lock?.status) &&
                typeof lock?.evidence==="string" && !!lock.evidence.trim());
        if(gate.verdict!=="PASS" || gate.machineFail || !Array.isArray(gate.hard_fails) || gate.hard_fails.length ||
            !Number.isFinite(gate.score) || gate.score<95 || gate.score>100 ||
            matches.length!==1 || !proven || approved.status!=="locked" || approved.videoPath!==stem ||
            !digest.safeParse(approved.sourceSha256).success || !digest.safeParse(approved.videoSha256).success ||
            approved.version!==approved.videoSha256 || receipt.status!=="artifact_ready" ||
            receipt.sha256!==approved.videoSha256 || receipt.imageSha256!==approved.sourceSha256 ||
            proof?.verification!=="verified" || proof?.model!=="muse-video-2.0" ||
            proof?.sha256!==approved.videoSha256 || typeof proof?.taskId!=="string" || proof.taskId!==receipt.taskId ||
            !/^[A-Za-z0-9_-]{1,160}$/.test(proof.taskId) || !Array.isArray(proof.receipts) || !proof.receipts.length ||
            !Array.isArray(receipt.v2Inputs) || proof.receipts.length!==receipt.v2Inputs.length ||
            !proof.receipts.every((r:{id:string;sha256:string;kind:string;role:string;order:number},i:number)=>
                typeof r?.id==="string" && !!r.id && r.order===i &&
                r.kind===(receipt.v2Inputs[i]?.kind??"image") &&
                r.role===receipt.v2Inputs[i]?.role && r.sha256===receipt.v2Inputs[i]?.sha256 &&
                digest.safeParse(r.sha256).success) ||
            new Set(proof.receipts.map((r:{id:string})=>r.id)).size!==proof.receipts.length)
            throw Error("Clip nối chưa có Gate 2 PASS và biên nhận V2 khớp.");
        const source=await exact("02_keyframes/kf_"+prior.scene+".jpg",20*1024*1024);
        const bytes=await exact(stem,50*1024*1024);
        if(hash(source)!==approved.sourceSha256 || hash(bytes)!==approved.videoSha256)
            throw Error("Clip nối hoặc khung nguồn đã thay đổi.");
        await writeFile(path.join(dir,row.scene+".mp4"),bytes,{flag:"wx"});
        Object.defineProperty(links,row.scene,{enumerable:true,value:{
            sha256:approved.videoSha256,scene:prior.scene,runId:prior.runId,taskId:proof.taskId,
        }});
    }
    await saveJson(path.join(dir,"links.json"),links);
}

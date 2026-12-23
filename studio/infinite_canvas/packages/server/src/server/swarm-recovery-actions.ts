import {createHash,createHmac,timingSafeEqual} from "node:crypto";
import {mkdir,readFile,readdir,rename,rm,stat,writeFile} from "node:fs/promises";
import {randomUUID} from "node:crypto";
import path from "node:path";
import {z} from "zod";
import {saveJson} from "./swarm-snapshot.js";

export type SceneMedia="image"|"video";
type Receipt={key?:string;requestKey?:string;credentialScope?:string;endpointHash?:string;taskId?:string;scene?:string;status?:string};
export type ScopedReceipt={file:string;key:string;value:Receipt;lineage:string;archived:boolean};
export type RecoveryProof={
    status:"processing"|"provider_succeeded_pending_artifact"|"confirmed_success"|"confirmed_not_created"|"confirmed_failed"|"unknown";
    category?:"account"|"network"|"provider"|"content"|"unknown";
    canRegenerate:boolean;
    lineage:string;
    observedAt:number;
    artifacts?:RecoveredArtifact[];
};
const hex=z.string().regex(/^[a-f0-9]{64}$/);
const artifactSchema=z.object({sha256:hex,bytes:z.number().int().positive(),mime:z.string().regex(/^(image|video)\/[a-z0-9.+-]+$/)});
type RecoveredArtifact=z.infer<typeof artifactSchema>;
const validId=z.string().regex(/^[A-Za-z0-9_-]{1,128}$/);
export const operatorProofSchema=z.object({
    status:z.enum(["processing","provider_succeeded_pending_artifact","confirmed_success","confirmed_not_created","confirmed_failed","unknown"]),
    category:z.enum(["account","network","provider","content","unknown"]).optional(),
    canRegenerate:z.boolean(),lineage:hex,observedAt:z.number().int().positive(),artifacts:z.array(artifactSchema).max(4).optional(),
});
const receiptSchema=z.object({
    key:z.string().optional(),requestKey:z.string().optional(),endpointHash:hex.optional(),credentialScope:hex.optional(),
    taskId:validId.optional(),scene:z.string().optional(),status:z.string().optional(),
}).passthrough();
function equalDigest(a:string,b:string) {
    return a.length===b.length && timingSafeEqual(Buffer.from(a),Buffer.from(b));
}

export async function readScopedReceipt(dir:string,kind:SceneMedia,episode:string,id:string):Promise<ScopedReceipt|undefined> {
    if(!validId.safeParse(id).success || typeof episode!=="string" || !episode) return undefined;
    const file=kind==="image"?path.join(dir,"02_keyframes","kf_"+id+".jpg.raw.jpg.request.json"):
        path.join(dir,"03_production","clips_raw",id+"_muse_raw.mp4.scene.json");
    const candidates=[file];
    const base=path.basename(file);
    const all:string[]=await readdir(path.dirname(file)).catch(():string[]=>[]);
    // Only terminal receipts, and only one unambiguous archived lineage.
    const archived=all.filter(name=>name.startsWith(base+".failed-"));
    if(!all.includes(base) && archived.length===1) candidates.push(path.join(path.dirname(file),archived[0]));
    for(const candidate of candidates) {
        const json=await readFile(candidate,"utf8").then(raw=>JSON.parse(raw)).catch(()=>undefined);
        const checked=receiptSchema.safeParse(json);
        if(!checked.success) continue;
        const value=checked.data;
        const key=kind==="image"?value.key:value.requestKey;
        if(value.scene!==episode+"_"+id || !key || !z.string().uuid().safeParse(key).success ||
            !value.credentialScope || !value.endpointHash) continue;
        const lineage=createHash("sha256").update(JSON.stringify([kind,value.scene,key,value.credentialScope,value.endpointHash])).digest("hex");
        return {file:candidate,key,value,lineage,archived:candidate!==file};
    }
    return undefined;
}

export function verifyReceiptConnection(receipt:ScopedReceipt,base:string,apiKey:string) {
    if(!receipt.value.endpointHash || !receipt.value.credentialScope) return false;
    return equalDigest(receipt.value.endpointHash,createHash("sha256").update(base).digest("hex")) &&
        equalDigest(receipt.value.credentialScope,createHmac("sha256",apiKey).update(receipt.key).digest("hex"));
}

type RouterResponse={status:number;body:unknown};
const requestView=z.object({
    id:validId,object:z.enum(["image.task","video"]),
    status:z.enum(["queued","running","succeeded","failed","cancelled","interrupted"]),
    execution:z.object({state:z.string().optional()}).optional(),
    error:z.object({code:z.string().optional(),acceptance:z.string().optional(),category:z.string().optional()}).nullable().optional(),
}).passthrough();
export async function reconcileScopedReceipt(kind:SceneMedia,receipt:ScopedReceipt,sendGet:()=>Promise<RouterResponse>,origin?:string,adopt?:(urls:string[])=>Promise<RecoveredArtifact[]>):Promise<RecoveryProof> {
    const base={lineage:receipt.lineage,observedAt:Date.now(),canRegenerate:false};
    let response:RouterResponse;
    try {response=await sendGet();}
    catch {return {...base,status:"unknown",category:"network"};}
    if(response.status===401||response.status===403) return {...base,status:"unknown",category:"account"};
    if(response.status!==200) return {...base,status:"unknown",category:response.status===404?"unknown":"provider"};
    const checked=requestView.safeParse(response.body);
    if(!checked.success) return {...base,status:"unknown",category:"unknown"};
    const task=checked.data;
    if(task.object!==(kind==="image"?"image.task":"video") || receipt.value.taskId && task.id!==receipt.value.taskId)
        return {...base,status:"unknown",category:"unknown"};
    const rawCategory=task.error?.category;
    const category=rawCategory==="service"?"provider":(["account","network","provider","content","unknown"] as const)
        .find(value=>value===rawCategory);
    const acceptance=task.error?.acceptance;
    const legacy=new Set(["media_submission_unknown","interrupted","image_partial","video_partial",
        "image_wait_expired","video_wait_expired","media_reconciliation_required"]);
    const ambiguous=task.execution?.state==="paused_unknown" || acceptance==="unknown" ||
        (task.status==="failed" && legacy.has(task.error?.code??"")); // conflicting absence vs partial evidence stays unknown
    if(ambiguous || task.status==="interrupted" || task.status==="cancelled")
        return {...base,status:"unknown",category:category??"unknown"};
    if(task.status==="queued" || task.status==="running") return {...base,status:"processing",category};
    if(task.status==="succeeded") {
        const result=task.result as {data?:{url?:unknown}[];url?:unknown;video_url?:unknown}|undefined;
        const urls=kind==="image" && Array.isArray(result?.data)
            ?result.data.map(row=>row?.url):[result?.url??result?.video_url];
        const assets=!!origin && urls.length>0 && urls.length<=4 && urls.every(value=>{
            try {
                if(typeof value!=="string") return false;
                const parsed=new URL(value,origin);
                return parsed.origin===origin && !parsed.username && !parsed.password && !parsed.search && !parsed.hash &&
                    parsed.pathname.startsWith("/v1/media/") && /^[A-Za-z0-9_%.~-]+$/.test(parsed.pathname.slice(10));
            } catch {return false;}
        });
        if(!assets || !origin || !adopt) return {...base,status:"provider_succeeded_pending_artifact",category:"provider"};
        let artifacts:RecoveredArtifact[];
        try {
            const downloaded=await adopt(urls.map(value=>new URL(value as string,origin).href));
            const verified=z.array(artifactSchema).length(urls.length).safeParse(downloaded);
            if(!verified.success) throw Error("Missing verified artifact");
            artifacts=verified.data;
        } catch {
            return {...base,status:"provider_succeeded_pending_artifact",category:"provider"};
        }
        if(!receipt.archived) {
            // Update only the exact saved intent; no request body, no media upload, no new key.
            const current=await readFile(receipt.file,"utf8").then(raw=>JSON.parse(raw)).catch(()=>undefined);
            if(current && current.scene===receipt.value.scene && current.credentialScope===receipt.value.credentialScope &&
                current.endpointHash===receipt.value.endpointHash && (current.key??current.requestKey)===receipt.key &&
                (!current.taskId||current.taskId===task.id) &&
                ["submitting","submission_unknown","submitted","remote_submitted"].includes(current.status)) {
                await saveJson(receipt.file,{...current,taskId:task.id,canReconcile:true});
            }
        }
        return {...base,status:"confirmed_success",category,artifacts};
    }
    if(task.error?.acceptance==="not_created") return {...base,status:"confirmed_not_created",category,canRegenerate:true};
    const content=task.error?.acceptance==="confirmed" && category==="content";
    const policy=/refus|policy|blocked|safety/i.test(task.error?.code??"");
    if(content) return {...base,status:"confirmed_failed",category,canRegenerate:!policy};
    return {...base,status:"unknown",category:category??"unknown"};
}

function sniffMedia(bytes:Buffer,kind:SceneMedia,mime:string):{mime:string;ext:string} {
    if(kind==="video" && mime==="video/mp4" && bytes.length>=24 && bytes.toString("ascii",4,8)==="ftyp")
        return {mime,ext:"mp4"};
    if(kind==="image" && mime==="image/jpeg" && bytes.length>=4 && bytes.subarray(0,3).equals(Buffer.from([255,216,255])))
        return {mime,ext:"jpg"};
    if(kind==="image" && mime==="image/png" && bytes.length>=16 &&
        bytes.subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10]))) return {mime,ext:"png"};
    if(kind==="image" && mime==="image/webp" && bytes.length>=16 &&
        bytes.toString("ascii",0,4)==="RIFF" && bytes.toString("ascii",8,12)==="WEBP") return {mime,ext:"webp"};
    throw Error("Recovery media content does not match its expected native type");
}

export async function quarantineRecoveredMedia({
    runDir,kind,receipt,urls,origin,apiKey,validate,
}:{
    runDir:string;kind:SceneMedia;receipt:ScopedReceipt;urls:string[];origin:string;apiKey:string;
    validate:(file:string,kind:SceneMedia)=>Promise<void>;
}):Promise<RecoveredArtifact[]> {
    const dir=path.join(runDir,"04_qc_reports","operator-recovered",receipt.lineage);
    await mkdir(dir,{recursive:true});
    const results=[];
    const maxBytes=kind==="image"?20*1024*1024:128*1024*1024;
    for(const [index,url] of urls.entries()) {
        const parsed=new URL(url);
        if(parsed.origin!==origin || parsed.username || parsed.password || parsed.search || parsed.hash ||
            !parsed.pathname.startsWith("/v1/media/")) throw Error("Unexpected Router asset URL");
        const response=await fetch(parsed,{headers:{Authorization:"Bearer "+apiKey},redirect:"error",signal:AbortSignal.timeout(60_000)});
        const length=Number(response.headers.get("Content-Length")??0);
        if(!response.ok || !response.body || !Number.isFinite(length) || length<0 || length>maxBytes)
            throw Error("Router asset download unavailable");
        const stream=response.body.getReader();
        const chunks:Buffer[]=[];
        let bytes=0;
        try {
            for(;;) {
                const packet=await stream.read();
                if(packet.done) break;
                bytes+=packet.value.byteLength;
                if(bytes>maxBytes) throw Error("Router asset exceeds size limit");
                chunks.push(Buffer.from(packet.value));
            }
        } finally {await stream.cancel().catch(()=>{});}
        if(length && bytes!==length) throw Error("Router asset is incomplete");
        const file=Buffer.concat(chunks,bytes);
        const {mime,ext}=sniffMedia(file,kind,(response.headers.get("Content-Type")??"").split(";")[0].trim().toLowerCase());
        const sha256=createHash("sha256").update(file).digest("hex");
        const destination=path.join(dir,index+"-"+sha256+"."+ext);
        const pending=path.join(dir,randomUUID()+".tmp."+ext);
        try {
            await writeFile(pending,file,{flush:true});
            await validate(pending,kind);
            if(createHash("sha256").update(await readFile(pending)).digest("hex")!==sha256 ||
                (await stat(pending)).size!==bytes) throw Error("Recovered media was changed during verification");
            await rename(pending,destination);
        } finally {await rm(pending,{force:true});}
        results.push({sha256,bytes,mime});
    }
    return results;
}

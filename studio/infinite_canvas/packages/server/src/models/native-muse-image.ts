import { createHash } from "node:crypto";
import axios, {type AxiosRequestConfig} from "axios";
import {buildModelApiUrl} from "@infinite-canvas/model-runtime/script";
import {ModelExecutionError, type LocalModelRequest,type ModelTaskRecovery} from "@infinite-canvas/shared/model-http";
import type {ModelCallUpstream} from "@infinite-canvas/shared/model-calls";

export type NativeMediaIntent = {
    kind?:"image"|"video";
    call: LocalModelRequest["call"];
    channelFingerprint: string;
    routerKey: string;
    upstreamId?: string;
};
export type NativeImageIntent = NativeMediaIntent;
type Connection = {baseUrl:string; apiKey:string};
type RouterTask = {id?:string;object?:string;status?:string;progress?:unknown;
    result?:{url?:string;video_url?:string;data?:{url?:string}[]};
    error?:{code?:string;category?:unknown;acceptance?:unknown;retryable?:unknown};
    execution?:{state?:unknown;attempt?:unknown;delayMs?:unknown;queuePosition?:unknown}};

type Transport=(config:AxiosRequestConfig)=>Promise<{status:number;data:unknown}>;
const send:Transport=config=>axios.request(config);
const kindOf=(intent:NativeMediaIntent)=>intent.kind??"image";
const paused=(intent:NativeMediaIntent,detail?:string)=>new ModelExecutionError(
    kindOf(intent)==="image"?"MODEL_IMAGE_TASK_PAUSED":"MODEL_TASK_PAUSED",detail);
const failed=(intent:NativeMediaIntent)=>new ModelExecutionError(
    kindOf(intent)==="image"?"MODEL_IMAGE_TASK_FAILED":"MODEL_TASK_FAILED");

export class NativeRecoveryError extends ModelExecutionError {
    constructor(error:ModelExecutionError,readonly recovery:ModelTaskRecovery) {super(error.code,error.detail);}
}


export function mediaIntentKey(taskId:string,kind:"image"|"video"="image") {
    return "studio-"+kind+"-"+createHash("sha256").update(taskId).digest("hex");
}
export const imageIntentKey=(taskId:string)=>mediaIntentKey(taskId,"image");

function parseTask(data:unknown,intent:NativeMediaIntent):RouterTask | undefined {
    const task=data as RouterTask | undefined;
    if (task?.object!==(kindOf(intent)==="image"?"image.task":"video") || typeof task.id!=="string" || !/^[A-Za-z0-9_-]{1,128}$/.test(task.id)
        || !["queued","running","succeeded","failed","cancelled","interrupted"].includes(task.status??"")) return undefined;
    return task;
}

function routerUrl(connection:Connection,endpoint:string) {
    const base=new URL(connection.baseUrl);
    if(!["http:","https:"].includes(base.protocol) || base.username || base.password || base.search || base.hash) {
        throw new ModelExecutionError("MODEL_CONFIG_MISSING","Địa chỉ MuseRouter không hợp lệ.");
    }
    return buildModelApiUrl(connection.baseUrl,endpoint);
}

function options(connection:Connection,intent:NativeImageIntent,signal:AbortSignal):AxiosRequestConfig {
    return {signal, timeout:20000,maxRedirects:0,validateStatus:()=>true,
        headers:{Authorization:"Bearer "+connection.apiKey,"Idempotency-Key":intent.routerKey}};
}

export async function submitNativeMuseImage({
    connection, intent, signal, prompt, options: extra, images, toBlob, persist, trace, transport=send,
}:{
    connection:Connection; intent:NativeImageIntent; signal:AbortSignal; prompt?:string; options?:Record<string,unknown>;
    images:string[];toBlob:(source:string)=>Promise<Blob>;persist:(intent:NativeImageIntent)=>Promise<void>;
    trace?:(entry:ModelCallUpstream)=>void;transport?:Transport;
}) {
    const allowed:Record<string,string>={"9:16":"9:16","1152x2016":"9:16","16:9":"16:9","1536x864":"16:9","1:1":"1:1","1024x1024":"1:1"};
    const raw=String(extra?.size || "16:9").trim().toLowerCase();
    const ratio=raw==="" || raw==="auto" ? "16:9" : allowed[raw];
    if(!ratio) throw new ModelExecutionError("MODEL_FAILED","Muse AI chỉ hỗ trợ ảnh 9:16, 16:9 hoặc 1:1.");
    if(images.length>4) throw new ModelExecutionError("MODEL_FAILED","Muse AI cho phép tối đa 4 ảnh tham chiếu.");
    const url=routerUrl(connection,images.length?"/images/edits":"/images/generations");
    const count=Math.max(1,Math.min(4,Number(extra?.count)||1));
    const fields={model:"muse-image",prompt:prompt??"",n:count,size:ratio,async:true,response_format:"url"};
    let body:FormData|typeof fields=fields;
    const attachments:string[]=[];
    if(images.length) {
        const form=new FormData();
        for(const [key,value] of Object.entries(fields)) form.set(key,String(value));
        for(const image of images) {
            const blob=await toBlob(image);
            attachments.push("["+blob.type+", "+Math.max(1,Math.round(blob.size/1024))+" KB]");
            form.append(images.length===1?"image":"image[]",blob,"ref.png");
        }
        body=form;
    }
    return sendNative({connection,intent,signal,url,body,persist,trace,transport,
        printable:{...fields,...(attachments.length?{[attachments.length===1?"image":"image[]"]:attachments}:{})}});
}

export async function submitNativeMuseVideo({
    connection,intent,signal,prompt,options:extra,images,toDataUrl,persist,trace,transport=send,
}:{
    connection:Connection;intent:NativeMediaIntent;signal:AbortSignal;prompt?:string;options?:Record<string,unknown>;
    images:string[];toDataUrl:(source:string)=>Promise<string>;persist:(intent:NativeMediaIntent)=>Promise<void>;
    trace?:(entry:ModelCallUpstream)=>void;transport?:Transport;
}) {
    const sec=Number(extra?.seconds??5);
    if(!Number.isFinite(sec) || sec<1 || sec>10) throw new ModelExecutionError("MODEL_FAILED","Muse Video chỉ hỗ trợ 1–10 giây.");
    const raw=String(extra?.size || "16:9").trim().toLowerCase();
    const [w,h]=/^\d+x\d+$/.test(raw)?raw.split("x").map(Number):[];
    const ratio=raw===""||raw==="auto"?"16:9":["16:9","9:16","1:1"].includes(raw)?raw:
        w&&h?Math.abs(w-h)<=32?"1:1":w>h?"16:9":"9:16":undefined;
    if(!ratio) throw new ModelExecutionError("MODEL_FAILED","Muse Video chỉ hỗ trợ 16:9, 9:16 hoặc 1:1.");
    const fields={model:"muse-video",prompt:prompt??"",duration:Math.floor(sec),size:ratio};
    const image=images[0]?await toDataUrl(images[0]):undefined;
    return sendNative({connection,intent,signal,url:routerUrl(connection,"/videos"),body:{...fields,...(image?{image}:{})},
        persist,trace,transport,printable:{...fields,...(image?{image:"[ảnh khung đầu]"}:{})}});
}

async function sendNative({connection,intent,signal,url,body,persist,trace,transport,printable}:{
    connection:Connection;intent:NativeMediaIntent;signal:AbortSignal;url:string;body:unknown;printable:unknown;
    persist:(intent:NativeMediaIntent)=>Promise<void>;trace?:(entry:ModelCallUpstream)=>void;transport:Transport;
}) {
    signal.throwIfAborted();
    await persist(intent);
    signal.throwIfAborted();
    const summary={method:"POST",url,headers:{Authorization:"***","Idempotency-Key":"***"},body:printable};
    let received:Awaited<ReturnType<Transport>>;
    try { received=await transport({...options(connection,intent,signal),method:"post",url,data:body}); }
    catch {
        signal.throwIfAborted();
        trace?.({...summary,error:"Response lost; reconciliation is read-only."});
        return intent;
    }
    const task=received.status>=200&&received.status<300?parseTask(received.data,intent):undefined;
    trace?.({...summary,status:received.status,response:task ? {id:task.id,status:task.status}:undefined});
    if(!task?.id) return intent; // Every unresolved outcome is reconciled by the same key, never POSTed again.
    const known={...intent,upstreamId:task.id};
    await persist(known);
    return known;
}

const number = (value:unknown,max:number)=>typeof value==="number" && Number.isFinite(value) && value>=0 && value<=max?value:undefined;
const categories=["account","network","provider","content","unknown"] as const;
function typedCategory(task:RouterTask):ModelTaskRecovery["category"] {
    const cat=task.error?.category==="service"?"provider":task.error?.category;
    if(categories.some(allowed=>allowed===cat)) return cat as ModelTaskRecovery["category"];
    const code=task.error?.code??"";
    return /account|auth|quota|proxy/.test(code)?"account":
        /network|timeout|connection/.test(code)?"network":
        /content|refused|policy|invalid_prompt/.test(code)?"content":code?"provider":undefined;
}
function observation(task:RouterTask):ModelTaskRecovery {
    const acceptance=task.error?.acceptance;
    const explicitProof=acceptance==="confirmed" || acceptance==="not_created";
    const legacyAmbiguity=new Set(["media_submission_unknown","interrupted","image_partial","video_partial",
        "image_wait_expired","video_wait_expired","media_reconciliation_required"]);
    const ambiguousLegacy=!explicitProof && (task.status==="interrupted" || task.status==="cancelled" ||
        (task.status==="failed" && legacyAmbiguity.has(task.error?.code??"")));
    const unknown=task.execution?.state==="paused_unknown" || acceptance==="unknown" || ambiguousLegacy;
    const phase=unknown?"paused_unknown":task.status==="succeeded"?"completed":
        task.status==="queued"||task.status==="running"?task.status:"failed";
    return {phase,category:typedCategory(task),
        acceptance:unknown?"unknown":task.error?.acceptance==="not_created"?"not_created":"confirmed",
        hasRouterReceipt:true,progress:number(task.progress,100),queuePosition:number(task.execution?.queuePosition,1_000_000),
        attempt:number(task.execution?.attempt,1_000_000),delayMs:number(task.execution?.delayMs,300_000)};
}

export async function lookupNativeMuseMedia(connection:Connection,intent:NativeMediaIntent,signal:AbortSignal,
    transport:Transport=send):Promise<{pending:true;intent?:NativeMediaIntent;recovery:ModelTaskRecovery}|
        {urls:string[];intent:NativeMediaIntent;recovery:ModelTaskRecovery}> {
    const url=routerUrl(connection,kindOf(intent)==="image"?"/images/generations/by-key/current":"/videos/by-key/current");
    const unresolved:ModelTaskRecovery={phase:"reconciling",category:"network",acceptance:"unknown",hasRouterReceipt:!!intent.upstreamId};
    let received:Awaited<ReturnType<Transport>>;
    try { received=await transport({...options(connection,intent,signal),method:"get",url}); }
    catch {signal.throwIfAborted();return {pending:true,recovery:unresolved};}
    if(received.status===404) throw new NativeRecoveryError(paused(intent,"Router chưa xác nhận tác vụ gốc. Không tự gửi lại."),
        {...unresolved,phase:"paused_unknown",category:"unknown"});
    if([401,403].includes(received.status)) throw new NativeRecoveryError(new ModelExecutionError(
        kindOf(intent)==="image"?"MODEL_IMAGE_CONNECTION_CHANGED":"MODEL_VIDEO_CONNECTION_CHANGED"),
        {...unresolved,phase:"paused_unknown",category:"account"});
    if(received.status!==200) return {pending:true,recovery:{...unresolved,category:"provider"}};
    const task=parseTask(received.data,intent);
    if(!task?.id || (intent.upstreamId && task.id!==intent.upstreamId)) throw new NativeRecoveryError(
        paused(intent,"Router không trả đúng mã tác vụ đã lưu."),{...unresolved,phase:"paused_unknown",category:"unknown"});
    const recovery=observation(task),known={...intent,upstreamId:task.id};
    if(recovery.phase==="paused_unknown" || task.status==="queued" || task.status==="running") {
        return {pending:true,intent:known,recovery};
    }
    if(task.status!=="succeeded") throw new NativeRecoveryError(failed(intent),recovery);
    const files=kindOf(intent)==="image"?task.result?.data:[{url:task.result?.url??task.result?.video_url}];
    if(!Array.isArray(files)||!files.length||files.length>4) throw new NativeRecoveryError(
        paused(intent,"Tác vụ đã hoàn tất nhưng chưa tải được tệp."),{...recovery,phase:"reconciling"});
    const origin=new URL(connection.baseUrl).origin;
    const urls=files.map(file=>{
        if(typeof file.url!=="string" || !file.url) throw paused(intent,"Router chưa trả đường dẫn tệp.");
        const source=new URL(file.url,connection.baseUrl);
        if(source.origin!==origin || !/^\/v1\/media\/[A-Za-z0-9_%.~-]+$/.test(source.pathname) ||
            source.search || source.hash || source.username || source.password)
            throw paused(intent,"Đường dẫn tệp không thuộc Router đã xác thực.");
        return source.href;
    });
    return {urls,intent:known,recovery};
}
export const lookupNativeMuseImage=lookupNativeMuseMedia;

import { checkMuseV2Result, museV2Download, loadMuseV2Inputs, museV2Wire, type V2Response } from "@infinite-canvas/model-runtime/muse-v2";
import { assertMuseV2Preflight, museApiStatus, museFileReuse, museV2Contract } from "@infinite-canvas/model-runtime/muse-v2-api";
import { isMuseV2, museV2Plan, type MuseReceipt } from "@infinite-canvas/shared/muse-v2";
import type { ScriptHost } from "@infinite-canvas/model-runtime/script";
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
    v2?: { seconds?: number; references: MuseReceipt[]; size: string; inputDigest: string; authenticatedResult?: boolean };
};
export type NativeImageIntent = NativeMediaIntent;
type Connection = {baseUrl:string; apiKey:string};
type RouterTask = V2Response & {id?:string;object?:string;status?:string;progress?:unknown;acceptance?:unknown;poll_after_seconds?:unknown;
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

export async function submitNativeMuseV2({
    connection, intent, signal, prompt, options: extra, images, videos, audios, host, persist, trace, transport = send,
}: {
    connection: Connection; intent: NativeMediaIntent; signal: AbortSignal; prompt?: string; options?: Record<string, unknown>;
    images: string[]; videos?: string[]; audios?: string[]; host: Pick<ScriptHost, "toBlob" | "toDataUrl">;
    persist: (intent: NativeMediaIntent) => Promise<void>; trace?: (entry: ModelCallUpstream) => void; transport?: Transport;
}) {
    if (!/^[!-~]{1,200}$/.test(intent.routerKey) || !intent.channelFingerprint) throw new ModelExecutionError("MODEL_TASK_CONFLICT");
    const plan = museV2Plan(intent.call.model, { images, videos, audios }, extra);
    if (plan.model !== "muse-" + kindOf(intent) + "-2.0") throw new ModelExecutionError("MODEL_CONFIG_MISSING");
    const catalog = await transport({
        ...options(connection, intent, signal), method: "get", url: routerUrl(connection, "/models"),
        headers: { Authorization: "Bearer " + connection.apiKey },
    }).catch(() => { signal.throwIfAborted(); throw new ModelExecutionError("MODEL_LIST_CONNECTION"); });
    if (catalog.status === 401 || catalog.status === 403) throw new ModelExecutionError("MODEL_LIST_AUTH");
    if (catalog.status === 429) throw new ModelExecutionError("MODEL_LIST_LIMITED");
    if (catalog.status !== 200) throw new ModelExecutionError("MODEL_LIST_FAILED");
    const contract = museV2Contract(catalog.data, plan.model);
    if (!contract.preflight && plan.references.some(ref => ref.name)) {
        throw new ModelExecutionError("MODEL_FAILED", "Router cũ chưa xác minh tên @ của tham chiếu V2. Chưa gửi lệnh.");
    }
    const headers = { Authorization: "Bearer " + connection.apiKey };
    const scope = createHash("sha256").update(JSON.stringify([connection.baseUrl, connection.apiKey, intent.call.groupId])).digest("hex");
    const claim = async (path: string, data?: unknown, missing = false) => {
        const response = await transport({
            signal, url: routerUrl(connection, path), headers, data,
            method: data === undefined ? "get" : "post", timeout: path === "/files" ? 120_000 : 45_000,
            maxRedirects: 0, validateStatus: () => true,
        }).catch(() => { signal.throwIfAborted(); throw museApiStatus(0); });
        if (missing && response.status === 404) return undefined;
        if (response.status < 200 || response.status >= 300) throw museApiStatus(response.status);
        return response.data;
    };
    const upload = contract.uploadedFiles ? museFileReuse(scope, {
        get: id => claim("/files/" + id, undefined, true), upload: form => claim("/files", form),
    }) : undefined;
    const inputs = await loadMuseV2Inputs(plan, host, true);
    const { fields, receipts } = await museV2Wire(plan, prompt ?? "", host, inputs, upload);
    if (contract.preflight) assertMuseV2Preflight(await claim("/media/preflight", fields), plan.model,
        { size: plan.size, seconds: plan.seconds, inputs });
    const url = routerUrl(connection, plan.seconds ? "/videos" : "/images/generations");
    // Independent of slot UUID, asset key, credentials and account. A second UI entry point
    // must not silently resubmit the same bytes and instructions while the original is held.
    const inputDigest = createHash("sha256").update(JSON.stringify([
        plan.model, fields.prompt, plan.size, plan.seconds, receipts,
    ])).digest("hex");
    const scoped = { ...intent, v2: { seconds: plan.seconds, references: receipts, size: plan.size, inputDigest,
        authenticatedResult: contract.authenticatedResult } };
    return sendNative({
        connection, intent: scoped, signal, url, body: fields, persist, trace, transport,
        printable: { model: plan.model, size: plan.size, duration: plan.seconds,
            references: receipts.map(({ name: _privateName, ...ref }) => ref) },
    });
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
    if (images.length > 1) throw new ModelExecutionError("SCRIPT_VIDEO_REFERENCES_UNSUPPORTED");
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
    if (intent.v2 && received.status >= 400 && received.status < 600) {
        const error = (received.data as RouterTask)?.error;
        if (error?.acceptance === "not_created") throw new NativeRecoveryError(
            new ModelExecutionError(kindOf(intent) === "image" ? "MODEL_IMAGE_TASK_FAILED" : "MODEL_TASK_FAILED",
                "Router từ chối tổ hợp V2 trước khi gửi Muse. Kiểm tra tệp, khả năng kênh và tham số."),
            { phase: "failed", acceptance: "not_created", category: typedCategory({ error }), hasRouterReceipt: false },
        );
    }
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
    const notCreated=acceptance==="not_created" || acceptance==="not_accepted";
    const explicitProof=acceptance==="confirmed" || acceptance==="accepted" || acceptance==="terminal_failure" || notCreated;
    const legacyAmbiguity=new Set(["media_submission_unknown","interrupted","image_partial","video_partial",
        "image_wait_expired","video_wait_expired","media_reconciliation_required"]);
    const ambiguousLegacy=!explicitProof && (task.status==="interrupted" || task.status==="cancelled" ||
        (task.status==="failed" && legacyAmbiguity.has(task.error?.code??"")));
    const unknown=task.execution?.state==="paused_unknown" || acceptance==="unknown" || ambiguousLegacy ||
        (isMuseV2(task.model ?? "") && ["cancelled","interrupted","failed"].includes(task.status ?? "") &&
            task.acceptance === "unknown" && !explicitProof);
    const phase=unknown?"paused_unknown":task.status==="succeeded"?"completed":
        task.status==="queued"||task.status==="running"?task.status:"failed";
    return {phase,category:typedCategory(task),
        acceptance:unknown?"unknown":notCreated?"not_created":"confirmed",
        hasRouterReceipt:true,progress:number(task.progress,100),queuePosition:number(task.execution?.queuePosition,1_000_000),
        attempt:number(task.execution?.attempt,1_000_000),
        delayMs:Math.max(number(task.execution?.delayMs,300_000) ?? 0, (number(task.poll_after_seconds,300) ?? 0)*1000) || undefined};
}

export async function lookupNativeMuseMedia(connection:Connection,intent:NativeMediaIntent,signal:AbortSignal,
    transport:Transport=send):Promise<{pending:true;intent?:NativeMediaIntent;recovery:ModelTaskRecovery}|
        {urls:string[];authenticateResult?:boolean;intent:NativeMediaIntent;recovery:ModelTaskRecovery}> {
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
    if (isMuseV2(intent.call.model)) {
        if (!intent.v2) throw paused(intent, "Thiếu bằng chứng đầu vào của yêu cầu V2.");
        let output;
        try {
            output = checkMuseV2Result(task, intent.call.model, intent.v2);
        } catch (error) {
            throw new NativeRecoveryError(paused(intent, error instanceof ModelExecutionError ? error.detail : undefined),
                { ...recovery, phase: "reconciling", category: "provider" });
        }
        const actual = task.reference_receipts as { id: string }[] | undefined;
        recovery.media = {
            requestedModel: intent.call.model, actualModel: task.actual_model, seconds: intent.v2.seconds,
            actualSeconds: task.result?.duration, output,
            references: intent.v2.references.map((ref, i) => ({ ...ref, id: actual![i].id })),
        };
    }
    const files=kindOf(intent)==="image"?task.result?.data:[{url:task.result?.url??task.result?.video_url}];
    if(!Array.isArray(files)||!files.length||files.length>(intent.v2 ? 1 : 4)) throw new NativeRecoveryError(
        paused(intent,"Tác vụ đã hoàn tất nhưng chưa tải được tệp."),{...recovery,phase:"reconciling"});
    const origin=new URL(connection.baseUrl).origin;
    let authenticateResult: boolean | undefined;
    const urls=files.map(file=>{
        if(typeof file.url!=="string" || !file.url) throw paused(intent,"Router chưa trả đường dẫn tệp.");
        if (recovery.media?.output) {
            const download = museV2Download(file.url, connection.baseUrl, recovery.media.output, task.id, intent.v2?.authenticatedResult);
            authenticateResult = download.authenticated;
            return download.url;
        }
        const source=new URL(file.url,connection.baseUrl);
        if(source.origin!==origin || !/^\/v1\/media\/[A-Za-z0-9_%.~-]+$/.test(source.pathname) ||
            source.search || source.hash || source.username || source.password)
            throw paused(intent,"Đường dẫn tệp không thuộc Router đã xác thực.");
        return source.href;
    });
    return {urls,authenticateResult,intent:known,recovery};
}
export const lookupNativeMuseImage=lookupNativeMuseMedia;

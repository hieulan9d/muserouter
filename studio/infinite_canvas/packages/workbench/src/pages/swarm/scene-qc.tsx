import type { ModelTaskRecovery } from "@infinite-canvas/shared/model-http";
import { useEffect, useState } from "react";
import { z } from "zod";
import { swarmFileUrl, type SwarmRun } from "@workbench/services/api/swarm";

const hash = z.string().regex(/^[a-f0-9]{64}$/i);
const score = z.number().min(0).max(100);
const version = z.object({
    version: z.union([z.string().min(1),z.number()]), imagePath:z.string().min(1).optional(),
    score:score.optional(), status:z.string().optional(),
});
const scene = z.object({
    id:z.string().regex(/^[\w-]+$/), version:version.shape.version.optional(), status:z.string(),
    imagePath:z.string().optional(), imageSha256:hash.optional(), score:score.nullish(),
    attempts:z.number().int().nonnegative().optional(), history:z.array(version).optional(),
    findings:z.array(z.object({
        category:z.string(), severity:z.enum(["blocking","warning"]), evidence:z.string().trim().min(1),
        repair:z.string(), preserve:z.string(),
    })).optional(),
    references:z.array(z.object({
        id:z.string(), sha256:hash, sourceSha256:hash.optional(), order:z.number().int().positive(), path:z.string().optional(),
        sources:z.array(z.object({id:z.string(),path:z.string().optional(),sourceSha256:hash,order:z.number().int().positive()})).optional(),
    })).optional(),
});
export type SceneQc = z.infer<typeof scene>;
export const qcDocument = z.object({schemaVersion:z.literal(1),scenes:z.array(scene)})
    .refine(doc=>new Set(doc.scenes.map(s=>s.id)).size===doc.scenes.length);

export const clipQcDocument = qcDocument.innerType().extend({scenes:z.array(scene.extend({
    videoPath:z.string().optional(), sourcePath:z.string().optional(), retryable:z.boolean().optional(),
    videoSha256:hash.optional(),sourceSha256:hash.optional(),
    history:z.array(version.extend({videoPath:z.string().optional()})).optional(),
}))}).refine(doc=>new Set(doc.scenes.map(s=>s.id)).size===doc.scenes.length);

export const continuityDocument = z.object({schemaVersion:z.literal(1), scenes:z.array(z.object({
    id:z.string(),locationId:z.string(),inputSha256:hash,needsReview:z.boolean(),
    master:z.object({status:z.enum(["approved","needs_qc","missing","not_required"]),path:z.string().optional(),sha256:hash.optional(),sourceShot:z.string().optional()}),
    locks:z.object({cast:z.array(z.object({id:z.string(),name:z.string(),appearance:z.string().optional(),outfit:z.string().optional(),seat:z.string().optional()})),
        offscreen:z.array(z.string()), axis:z.string().optional(), lighting:z.string().optional(), layout:z.string().optional(), props:z.array(z.unknown()),
        action:z.string().optional(),eyeline:z.string().optional()}),
    waiting:z.array(z.string()),references:z.array(z.object({id:z.string(),path:z.string(),sha256:hash})),
}))});
export type Continuity = z.infer<typeof continuityDocument>["scenes"][number];
export type ClipQc = z.infer<typeof clipQcDocument>["scenes"][number];

export function continuityReportPath(run:SwarmRun) {
    return [...run.steps.flatMap(s=>s.artifacts??[]), ...(run.artifacts??[])]
        .reverse().map(a=>scopedPath(run.runId,a.path)).find(p=>p?.endsWith("/01_blueprint/continuity.json"))
        ?? "01_blueprint/continuity.json";
}

const masterLabels:Record<Continuity["master"]["status"],string> = {
    approved:"Đã duyệt",needs_qc:"Chưa duyệt",missing:"Thiếu ảnh chuẩn",not_required:"Không bắt buộc",
};
export function ContinuityDetails({run,entry}:{run:Pick<SwarmRun,"projectId"|"runId">;entry:Continuity}) {
    const master=entry.master.path && scopedPath(run.runId,entry.master.path);
    return <details className="mt-2 space-y-1 text-xs">
        <summary className="cursor-pointer">Ảnh chuẩn bối cảnh ({entry.locationId}) · {masterLabels[entry.master.status]}</summary>
        {entry.master.sourceShot && <p>Cảnh gốc: {entry.master.sourceShot}</p>}
        {entry.needsReview && <p>Cần kiểm tra lại dữ liệu nối cảnh.</p>}
        {!!entry.waiting.length && <p>Đang chờ: {entry.waiting.join(", ")}</p>}
        {master && <Frame projectId={run.projectId} path={master} digest={entry.master.sha256} title="Ảnh chuẩn bối cảnh"/>}
        {entry.master.sha256 && <p className="break-all">SHA-256 ảnh chuẩn: {entry.master.sha256}</p>}
        {entry.locks.cast.map(actor=><p key={actor.id}>{[actor.name,actor.appearance,actor.outfit,actor.seat].filter(Boolean).join(" · ")}</p>)}
        {!!entry.locks.offscreen.length && <p>Ngoài khung: {entry.locks.offscreen.join(", ")}</p>}
        {[entry.locks.axis,entry.locks.lighting,entry.locks.layout,entry.locks.action,entry.locks.eyeline].filter(Boolean).map((text,index)=><p key={index}>{text}</p>)}
        {entry.locks.props.map((prop,index)=><p className="break-words" key={index}>Đạo cụ: {typeof prop==="string"?prop:JSON.stringify(prop)}</p>)}
        {entry.references.map((ref,index)=><p className="break-all" key={index}>{ref.id} · {ref.path} · SHA-256 {ref.sha256}</p>)}
    </details>;
}

export function ClipDetails({run,entry}:{run:Pick<SwarmRun,"projectId"|"runId">;entry:ClipQc}) {
    const source=entry.sourcePath && scopedPath(run.runId,entry.sourcePath);
    const clip=entry.videoPath && scopedPath(run.runId,entry.videoPath);
    return <div className="space-y-1">
        <strong>Gate 2 · {sceneStatus(entry.status)}</strong>
        <p>{entry.score==null?"Chưa có điểm video":"QC video "+entry.score+"/100"}{entry.attempts!=null && " · Đã sửa "+entry.attempts+" lần"}</p>
        {entry.findings?.map((finding,index)=><p key={index}><strong>{finding.severity==="blocking"?"Bắt buộc sửa":"Cảnh báo"}</strong> · {finding.evidence} · Sửa: {finding.repair} · Giữ: {finding.preserve}</p>)}
        {source && <a className="block break-all underline" target="_blank" rel="noreferrer" href={swarmFileUrl(run.projectId,source)}>Ảnh nguồn: {source}</a>}
        {clip && <a className="block break-all underline" target="_blank" rel="noreferrer" href={swarmFileUrl(run.projectId,clip)}>Clip được chấm: {clip}</a>}
        {entry.videoSha256 && <p className="break-all">SHA-256 video: {entry.videoSha256}</p>}
        {entry.sourceSha256 && <p className="break-all">SHA-256 ảnh nguồn: {entry.sourceSha256}</p>}
        {!!entry.history?.length && <details><summary className="cursor-pointer">Các phiên bản video đã chấm</summary>
            {entry.history.map((item,index)=>{
                const path=item.videoPath && scopedPath(run.runId,item.videoPath);
                return <p key={index}>Bản {String(item.version).slice(0,10)} {item.score!=null && "· "+item.score+"/100"} {path && <a className="underline" target="_blank" rel="noreferrer" href={swarmFileUrl(run.projectId,path)}>Xem video</a>}</p>;
            })}
        </details>}
        {entry.retryable && <p>QC đã xác định lỗi cần sửa ở clip này. Việc quay lại còn phụ thuộc trạng thái lượt chạy và ảnh nguồn.</p>}
    </div>;
}

const recoveryPhase:Record<ModelTaskRecovery["phase"],string> = {
    submitting:"Đang gửi",queued:"Chờ Router",running:"Đang tạo",reconciling:"Đang đối soát yêu cầu cũ",
    paused_unknown:"Chưa xác minh kết quả · tạm giữ",completed:"Đã có kết quả",failed:"Đã xác nhận thất bại",
};
const recoveryCategory:Record<NonNullable<ModelTaskRecovery["category"]>,string> = {
    account:"Tài khoản",network:"Mạng",provider:"Dịch vụ Muse",content:"Nội dung",unknown:"Chưa rõ",
};
export function MediaRecoveryDetails({kind,recovery}:{kind:"image"|"video";recovery:ModelTaskRecovery}) {
    const unsettled=recovery.acceptance==="unknown" || recovery.phase==="paused_unknown" || recovery.phase==="reconciling";
    const phase=Object.hasOwn(recoveryPhase,recovery.phase) ? recoveryPhase[recovery.phase] : "Chưa rõ";
    const category=recovery.category && Object.hasOwn(recoveryCategory,recovery.category) ? recoveryCategory[recovery.category] : undefined;
    return <div className="mt-1 rounded-md border border-border p-2 text-xs" role="status">
        <strong>{kind==="image"?"Ảnh":"Video"} · {phase}</strong>
        {category && <p>Nhóm nguyên nhân: {category}</p>}
        {recovery.hasRouterReceipt && <p>Đã lưu biên nhận Router của yêu cầu gốc.</p>}
        {typeof recovery.progress==="number" && recovery.progress>=0 && recovery.progress<=100 && <p>Tiến độ Router: {recovery.progress}%</p>}
        {typeof recovery.queuePosition==="number" && recovery.queuePosition>0 && <p>Vị trí hàng chờ: {recovery.queuePosition}</p>}
        {unsettled && <p>Chỉ đối soát yêu cầu cũ. Chưa gửi yêu cầu tạo lại.</p>}
    </div>;
}

const labels:Record<string,string> = {
    waiting_router:"Chờ Router", generating:"Đang tạo", qc:"Đang QC", locked:"Đã khóa",
    needs_review:"Cần can thiệp", pending:"Đang chờ", remote_submitted:"Đã gửi Router", failed:"Không thành công",
    existing:"Đã có tệp", artifact_ready:"Đã có tệp", waiting_dependency:"Chờ cảnh trước",
    submission_unknown:"Chưa xác minh đã gửi", remote_failed:"Router xác nhận thất bại",
    submitted:"Đã gửi Router", reconciling:"Đang đối soát", interrupted:"Bị gián đoạn",
};
export function sceneStatus(value:string) {
    return Object.hasOwn(labels,value) ? labels[value] : value;
}
export function scopedPath(runId:string, path:string) {
    const local=path.replaceAll("\\","/");
    if (!local || /[:?#\0]/.test(local) || local.split("/").some(part=>!part || part.startsWith("."))) return;
    const prefix="runs/"+runId+"/";
    if (local.startsWith("runs/")) return local.startsWith(prefix) ? local : undefined;
    return prefix+local;
}

export function useRunReport<T>(run:SwarmRun,path:string,schema:z.ZodType<T, z.ZodTypeDef, unknown>) {
    const [state,setState]=useState<{data?:T;missing?:boolean;error?:string}>({});
    const reportPath=scopedPath(run.runId,path);
    const declared=[...(run.artifacts??[]),...run.steps.flatMap(s=>s.artifacts??[])]
        .some(a=>a.path.replaceAll("\\","/")===reportPath);
    useEffect(()=>{
        const ctrl=new AbortController();
        let timer:number|undefined;
        const read=async()=>{
            try {
                if (!reportPath) throw Error();
                const res=await fetch(swarmFileUrl(run.projectId,reportPath),{cache:"no-store",signal:ctrl.signal});
                if (res.status===404 && !declared) {
                    if (!ctrl.signal.aborted) setState({missing:true});
                    return;
                }
                if (!res.ok) throw Error();
                const data=schema.parse(await res.json());
                if (!ctrl.signal.aborted) setState({data});
            } catch {
                if (!ctrl.signal.aborted) setState({error:"Không đọc được dữ liệu. Hãy kiểm tra tệp nguồn."});
            } finally {
                if (!ctrl.signal.aborted && run.status==="running") timer=window.setTimeout(read,5000);
            }
        };
        void read();
        return ()=>{ctrl.abort();window.clearTimeout(timer)};
    },[reportPath,run.projectId,run.status,run.currentStepId,run.revision,declared,schema]);
    return {...state,reportPath};
}

export function useSceneReport(run:SwarmRun) {
    const report=useRunReport(run,"04_qc_reports/scene_qc.json",qcDocument);
    return {...report,reportPath:report.reportPath??"",scenes:report.missing ? [] : report.data?.scenes};
}

export function Frame({projectId,path,digest,title}:{projectId:string;path:string;digest?:string;title:string}) {
    const url=swarmFileUrl(projectId,path,{v:digest});
    const [loaded,setLoaded]=useState<{src:string;error?:boolean}>();
    useEffect(()=>{
        const ctrl=new AbortController();
        let blobUrl:string|undefined;
        setLoaded(undefined);
        void (async()=>{
            const res=await fetch(url,{signal:ctrl.signal,cache:"no-cache"});
            if (!res.ok) throw Error();
            const blob=await res.blob();
            if (digest) {
                if (!crypto.subtle) throw Error();
                const bytes=new Uint8Array(await crypto.subtle.digest("SHA-256",await blob.arrayBuffer()));
                if (Array.from(bytes,x=>x.toString(16).padStart(2,"0")).join("")!==digest.toLowerCase()) throw Error();
            }
            if (!ctrl.signal.aborted) {
                blobUrl=URL.createObjectURL(blob);
                setLoaded({src:blobUrl});
            }
        })().catch(()=>{if (!ctrl.signal.aborted) setLoaded({src:"",error:true})});
        return ()=>{ctrl.abort();if(blobUrl)URL.revokeObjectURL(blobUrl)};
    },[url,digest]);
    return <figure className="min-w-0 space-y-1">
        <figcaption className="font-medium">{title}</figcaption>
        {loaded?.error ? <p role="status">Ảnh đã thay đổi hoặc không đọc được.</p> : !loaded ? <p>Đang đọc ảnh…</p> :
            <a href={loaded.src} target="_blank" rel="noreferrer"><img alt={title} src={loaded.src} onError={()=>setLoaded({src:"",error:true})}
                className="max-h-60 w-full rounded-md bg-muted object-contain" /></a>}
        <span className="block break-all text-[11px] text-muted-foreground">{path}</span>
    </figure>;
}

function ReferenceSource({run,path}:{run:Pick<SwarmRun,"projectId"|"runId">;path?:string}) {
    if (!path) return null;
    const local=scopedPath(run.runId,path);
    return local ? <a href={swarmFileUrl(run.projectId,local)} target="_blank" rel="noreferrer" className="underline">{path}</a> : null;
}

export function SceneDetails({run,report}:{run:Pick<SwarmRun,"projectId"|"runId">;report:SceneQc}) {
    const [previous,setPrevious]=useState<number>();
    const history=report.history??[];
    const older=history[previous??history.length-1];
    const currentPath=report.imagePath && scopedPath(run.runId,report.imagePath);
    const oldPath=older?.imagePath && scopedPath(run.runId,older.imagePath);
    const oldDigest=older && hash.safeParse(older.version);
    return <div className="mt-2 space-y-2 text-xs">
        <div className="flex flex-wrap gap-x-4 gap-y-1">
            <strong>{sceneStatus(report.status)}</strong>
            <span>{report.score==null?"Chưa có điểm":"QC "+report.score+"/100"}</span>
            {report.attempts!=null && <span>Đã sửa {report.attempts} lần</span>}
            {report.version!=null && <span title={String(report.version)}>Bản {String(report.version).slice(0,10)}</span>}
        </div>
        {report.findings?.map((finding,index)=><div className="rounded-md bg-muted/50 p-2" key={index}>
            <strong className={finding.severity==="blocking"?"text-destructive":""}>{finding.severity==="blocking"?"Bắt buộc sửa":"Cảnh báo"} · {finding.category}</strong>
            <p>{finding.evidence}</p><p>Sửa: {finding.repair}</p><p>Giữ: {finding.preserve}</p>
        </div>)}
        {history.length>0 && <label className="flex flex-wrap items-center gap-2">So sánh với
            <select className="rounded-md border border-border bg-background p-1" value={previous??history.length-1}
                onChange={event=>setPrevious(Number(event.target.value))}>
                {history.map((v,index)=><option key={index} value={index}>Bản {String(v.version).slice(0,10)} {v.score!=null?"· "+v.score+"/100":""} {v.status?sceneStatus(v.status):""}</option>)}
            </select>
        </label>}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {older && !oldPath && <p>Phiên bản cũ chỉ còn kết quả QC, không có ảnh lưu riêng.</p>}
            {oldPath && <Frame key={oldPath+older.version} projectId={run.projectId} path={oldPath} digest={oldDigest?.success?oldDigest.data:undefined} title={report.id+" · Trước"}/>}
            {currentPath && <Frame key={currentPath+report.version} projectId={run.projectId} path={currentPath} digest={report.imageSha256} title={report.id+" · Bản được chấm"}/>}
        </div>
        {report.references ? <details>
            <summary className="cursor-pointer">Ảnh trong yêu cầu gửi Router ({report.references.length})</summary>
            {[...report.references].sort((a,b)=>a.order-b.order).map(ref=><div key={ref.order} className="mt-1 break-all rounded-md bg-muted/50 p-2">
                <strong>{ref.order}. {ref.id}</strong> <ReferenceSource run={run} path={ref.path}/>
                <div>SHA-256 payload: {ref.sha256}</div>
                {ref.sourceSha256 && <div>SHA-256 nguồn: {ref.sourceSha256}</div>}
                {!!ref.sources?.length && <ol className="mt-1 space-y-1">
                    {[...ref.sources].sort((a,b)=>a.order-b.order).map(source=><li key={source.order}>
                        Ô P{source.order} · {source.id} <ReferenceSource run={run} path={source.path}/> · SHA-256 nguồn: {source.sourceSha256}
                    </li>)}
                </ol>}
            </div>)}
        </details> : <p className="text-muted-foreground">Chưa có biên nhận ảnh đã gửi cho phiên bản này.</p>}
    </div>;
}

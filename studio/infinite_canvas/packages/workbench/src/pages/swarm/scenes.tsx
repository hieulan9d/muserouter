import {useState,useEffect,useRef} from "react";
import {Button} from "@infinite-canvas/plugin-sdk/ui/button";
import {changeSwarmScene,inspectScenes,swarmFileUrl,type SceneInventory,type SceneMedia,type SceneObservation,type SceneRecoveryAction,type SwarmSceneChange,type SwarmRun} from "@workbench/services/api/swarm";
import {ClipDetails,ContinuityDetails,MediaRecoveryDetails,SceneDetails,clipQcDocument,continuityDocument,continuityReportPath,sceneStatus,useRunReport,useSceneReport} from "./scene-qc";

export type RepairAction = "repair_image" | "repair_video";
const recoveryTitles:Record<SceneRecoveryAction,string> = {reconcile:"Đối soát lại",regenerate:"Tạo lại có xác nhận",skip:"Bỏ qua cảnh"};
const repairTitles:Record<RepairAction,string> = {repair_image:"Sửa riêng ảnh",repair_video:"Quay lại riêng video"};

export function sceneVideoUnsettled(status?:string) {
    return status==="submission_unknown" || status==="remote_submitted" || status==="submitted" || status==="reconciling";
}

function repairHeld(row:SceneInventory["scenes"][number] | undefined,action:RepairAction) {
    const video=action==="repair_video";
    const state=video?row?.recovery?.video:row?.recovery?.image;
    return state?.phase==="paused_unknown" || state?.phase==="reconciling" || state?.acceptance==="unknown" ||
        (video && sceneVideoUnsettled(row?.status));
}

export function SceneRepairButtons({row,id,busy,uncertain,onRepair}:{
    row?:SceneInventory["scenes"][number]; id:string; busy:boolean;
    uncertain?:{scene:string;action:RepairAction};
    onRepair:(action:RepairAction)=>void;
}) {
    return <div className="mt-2 flex flex-wrap gap-2">
        {(["repair_image","repair_video"] as const).map(action=>{
            if (row?.recoveryActions?.[action==="repair_image"?"image":"video"]) return null;
            const capability=row?.actions?.[action];
            const same=uncertain?.action===action && uncertain.scene===id;
            const held=repairHeld(row,action);
            return <div key={action} className="space-y-1">
                <Button variant="outline" size="sm" disabled={busy||held||capability?.allowed!==true|| (!!uncertain&&!same)}
                    onClick={()=>onRepair(action)}>{same?"Kiểm tra lại lệnh · ":""}{repairTitles[action]} {id}</Button>
                {(held || !capability?.allowed) && <p className="text-xs text-muted-foreground">{held ? "Yêu cầu này chưa có kết quả xác nhận từ Router. Chỉ kiểm tra trạng thái, chưa gửi yêu cầu tạo lại." : capability?.reason ?? "Server chưa xác nhận có thể dùng."}</p>}
            </div>;
        })}
    </div>;
}

type RecoveryCommand = SwarmSceneChange & {media:SceneMedia;action:SceneRecoveryAction};

function recoveryBlocked(row:SceneInventory["scenes"][number],media:SceneMedia,action:SceneRecoveryAction) {
    const capabilities=row.recoveryActions?.[media];
    const observed=capabilities?.observation?.status;
    return capabilities?.[action]?.allowed!==true ||
        (action==="regenerate"&&observed!=="confirmed_not_created"&&observed!=="confirmed_failed");
}

const observationLabels:Record<SceneObservation["status"],string>={
    processing:"Router vẫn đang xử lý.",
    provider_succeeded_pending_artifact:"Router báo thành công, nhưng chưa xác minh được tệp. Chưa đạt Gate; không tạo lại.",
    confirmed_success:"Đã xác minh tệp từ Router. Tệp vẫn cần được duyệt qua Gate.",
    confirmed_not_created:"Router xác nhận chưa tạo kết quả.",
    confirmed_failed:"Router xác nhận yêu cầu gốc thất bại.",
    unknown:"Chưa xác minh được kết quả của yêu cầu gốc.",
};
const observationCategories:Record<NonNullable<SceneObservation["category"]>,string>={
    network:"Mạng",account:"Tài khoản",provider:"Dịch vụ Muse",content:"Nội dung",unknown:"Chưa rõ",
};
function observationText(observation:SceneObservation) {
    const label=Object.hasOwn(observationLabels,observation.status)?observationLabels[observation.status]:observationLabels.unknown;
    const category=observation.category && Object.hasOwn(observationCategories,observation.category) ? observationCategories[observation.category]:undefined;
    return category?label+" Nhóm nguyên nhân: "+category+".":label;
}

export function SceneRecoveryButtons({row,media,busy,pending,onAction}:{
    row:SceneInventory["scenes"][number];media:SceneMedia;busy:boolean;pending?:RecoveryCommand;
    onAction:(action:SceneRecoveryAction)=>void;
}) {
    const capabilities=row.recoveryActions?.[media];
    const skipped=row.skipped?.[media];
    if (!capabilities && !skipped) return null;
    return <fieldset className="mt-2 space-y-1 rounded-md border border-border p-2">
        <legend className="px-1 text-xs font-medium">Khôi phục {media==="image"?"ảnh":"video"} · {row.id}</legend>
        {skipped && <p role="status" className="text-xs">Đã bỏ qua · Không tính là đã hoàn tất hoặc đã đạt Gate.
            {skipped.reason && " Lý do: "+skipped.reason}</p>}
        {capabilities?.observation && <p className="text-xs">Đối soát gần nhất: {observationText(capabilities.observation)} <time dateTime={capabilities.observation.checkedAt}>{new Date(capabilities.observation.checkedAt).toLocaleString("vi")}</time></p>}
        {capabilities && <div className="flex flex-wrap gap-2">
            {(["reconcile","regenerate","skip"] as const).map(action=>{
                const same=pending?.action===action && pending.media===media && pending.scene===row.id;
                const disabled=recoveryBlocked(row,media,action) || (!!pending&&!same&&action!=="reconcile");
                return <div key={action}>
                    <Button type="button" size="sm" variant="outline" disabled={busy||disabled}
                        aria-label={recoveryTitles[action]+" "+(media==="image"?"ảnh ":"video ")+row.id}
                        onClick={()=>onAction(action)}>{same?"Kiểm tra lệnh · ":""}{recoveryTitles[action]}</Button>
                    {disabled && capabilities[action]?.reason && <p className="max-w-56 text-xs text-muted-foreground">{capabilities[action].reason}</p>}
                </div>;
            })}
        </div>}
    </fieldset>;
}
export function Scenes({run,refresh}:{run:SwarmRun;refresh:()=>Promise<void>}){
    const [data,setData]=useState<SceneInventory>();
    const [expanded,setExpanded]=useState<string>();
    const [busy,setBusy]=useState(false);
    const command=useRef<{scene:string;action:RepairAction;revision:number;commandId:string} | undefined>(undefined);
    const sending=useRef(false);
    const recoveryCommand=useRef<RecoveryCommand | undefined>(undefined);
    const [notice,setNotice]=useState("");
    const [unknown,setUnknown]=useState(false);
    const [error,setError]=useState("");
    const [readError,setReadError]=useState("");
    const [reload,setReload]=useState(0);
    const report=useSceneReport(run);
    const clipReport=useRunReport(run,"04_qc_reports/scene_video_qc.json",clipQcDocument);
    const continuity=useRunReport(run,continuityReportPath(run),continuityDocument);
    useEffect(()=>{
        let current=true;
        let timer:number|undefined;
        const read=async()=>{
            try {
                const next=await inspectScenes(run.projectId,run.runId);
                if(current){setData(next);setReadError("")}
            } catch {
                if(current){setData(undefined);setReadError("Không đọc được danh sách cảnh.")}
            } finally {
                if(current && run.status==="running") timer=window.setTimeout(read,5000);
            }
        };
        void read();
        return ()=>{current=false;window.clearTimeout(timer)};
    },[run.projectId,run.runId,run.status,run.revision,reload]);
    const produce=run.steps.findIndex(step=>step.stepId==="step_produce");
    const editable=["completed","failed","paused"].includes(run.status) && produce>=0 &&
        run.steps.slice(0,produce).every(step=>step.status==="completed");
    const change=async(scene:string,version?:number)=>{
        if(!data || busy || sending.current || unknown || !editable || repairHeld(data.scenes.find(s=>s.id===scene),"repair_video"))return;
        if(!window.confirm((version?"Chọn video V"+version:"Chuẩn bị quay lại video")+" cho "+scene+"? Bản cũ sẽ được giữ. Hậu kỳ và QC cần chạy lại. Chưa gọi AI cho đến khi bạn tiếp tục."))return;
        setBusy(true);setError("");
        try{
            await changeSwarmScene(run.projectId,run.runId,{revision:data.revision,commandId:crypto.randomUUID(),scene,action:version?"select":"retake",version});
            await refresh();
            setReload(value=>value+1);
        }catch{setError("Không thể đổi phiên bản. Hãy tải lại trạng thái cảnh rồi thử lại.")}finally{setBusy(false)}
    };
    const repair=async(scene:string,action:RepairAction)=>{
        const row=data?.scenes.find(s=>s.id===scene);
        if(sending.current||busy||!data||row?.actions?.[action]?.allowed!==true ||
            repairHeld(row,action))return;
        const prior=command.current;
        const repeat=prior?.scene===scene && prior.action===action && prior.revision===data.revision;
        if(!window.confirm(repeat ? "Gửi lại cùng mã yêu cầu để kiểm tra hoặc nối tiếp lệnh chưa xác nhận?"
            : repairTitles[action]+" "+scene+"? Chỉ tạo lại nội dung của cảnh này rồi chấm lại Gate tương ứng. Có thể tốn phí ngay."))return;
        const request=repeat?prior:{scene,action,revision:data.revision,commandId:crypto.randomUUID()};
        command.current=request;
        sending.current=true;setBusy(true);setError("");setNotice("");setUnknown(false);
        try {
            await changeSwarmScene(run.projectId,run.runId,request);
            command.current=undefined;
            setNotice("Server đã nhận lệnh "+repairTitles[action].toLowerCase()+" "+scene+".");
        } catch {
            setUnknown(true);
            setError("Chưa xác nhận lệnh sửa. Đã yêu cầu đọc lại trạng thái; không tự gửi lệnh mới.");
        } finally {
            // Discard old revision/capabilities before a new command can be sent.
            setData(undefined);
            try { await refresh(); } catch { /* The inventory refresh below reports errors. */ }
            setReload(v=>v+1);
            sending.current=false;setBusy(false);
        }
    };
    const recover=async(scene:string,media:SceneMedia,action:SceneRecoveryAction)=>{
        const row=data?.scenes.find(s=>s.id===scene);
        if(sending.current||busy||!data||!row||recoveryBlocked(row,media,action))return;
        const prior=recoveryCommand.current;
        const repeat=prior?.scene===scene && prior.media===media && prior.action===action && prior.revision===data.revision;
        if(prior?.revision===data.revision && !repeat && action!=="reconcile")return;
        let request:RecoveryCommand;
        if (repeat) {
            if(action!=="reconcile" && !window.confirm("Gửi lại đúng mã lệnh đã xác nhận? Không tạo mã mới."))return;
            request=prior;
        } else {
            request={scene,media,action,revision:data.revision,commandId:crypto.randomUUID()};
            if(action!=="reconcile") {
                const warn=action==="skip" ? "Bản gốc được giữ. Bỏ qua không tính là hoàn tất và không thay cho ảnh hoặc clip bắt buộc ở Gate."
                    : "Chỉ tạo lại "+(media==="image"?"ảnh":"video")+" cảnh "+scene+" từ đầu vào đã duyệt. Có thể phát sinh phí ngay.";
                const reason=window.prompt(warn+" Nhập lý do, hoặc hủy:");
                if(!reason?.trim())return;
                if(reason.trim().length>1000){setError("Lý do tối đa 1.000 ký tự.");return;}
                if(!window.confirm(warn+" Xác nhận "+recoveryTitles[action].toLowerCase()+"?"))return;
                request={...request,confirmed:true,reason:reason.trim()};
            }
        }
        if(action!=="reconcile")recoveryCommand.current=request;
        sending.current=true;setBusy(true);setNotice("");setError("");
        try {
            const receipt=await changeSwarmScene(run.projectId,run.runId,request);
            if(recoveryCommand.current===request)recoveryCommand.current=undefined;
            setNotice(action==="reconcile" ? typeof receipt.outcome==="object" && receipt.outcome ? observationText(receipt.outcome) : "Chưa có kết luận khi đối soát yêu cầu gốc."
                : "Server đã nhận lệnh "+recoveryTitles[action].toLowerCase()+" "+scene+".");
        } catch {
            setError(action==="reconcile"?"Chưa đối soát được yêu cầu gốc. Không có yêu cầu tạo mới."
                :"Chưa xác nhận lệnh. Đọc lại trạng thái, không tự gửi lệnh mới.");
        } finally {
            setData(undefined);
            try { await refresh(); } catch { /* GET reads the inventory again below. */ }
            setReload(v=>v+1);
            sending.current=false;setBusy(false);
        }
    };
    const ids=[...new Set([...(data?.scenes??[]).map(s=>s.id),...(report.scenes??[]).map(s=>s.id),...(clipReport.data?.scenes??[]).map(s=>s.id),...(continuity.data?.scenes??[]).map(s=>s.id)])];
    if(!ids.length && !error && !readError && !report.error && data && report.scenes)return null;
    return <section className="min-w-0 rounded-xl border border-border bg-card p-4 text-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-medium">QC và phiên bản từng cảnh</h3>
            {!!report.scenes?.length && <a className="break-all text-xs underline" target="_blank" rel="noreferrer"
                href={swarmFileUrl(run.projectId,report.reportPath)}>Nguồn: scene_qc.json</a>}
        </div>
        {notice&&<p role="status">{notice}</p>}
        {error&&<p role="alert" className="text-destructive">{error} <button type="button" className="underline" onClick={()=>setReload(v=>v+1)}>Đọc lại</button></p>}
        {readError&&<p role="alert" className="text-destructive">{readError} <button type="button" className="underline" onClick={()=>setReload(v=>v+1)}>Đọc lại</button></p>}
        {report.error&&<p role="alert" className="text-destructive">{report.error}</p>}
        {clipReport.error&&<p role="alert" className="text-destructive">Gate 2: {clipReport.error}</p>}
        {continuity.error&&<p role="alert" className="text-destructive">Ảnh chuẩn bối cảnh: {continuity.error}</p>}
        {data?.scenes.some(s=>repairHeld(s,"repair_image")||repairHeld(s,"repair_video")) && <p role="status" className="text-xs">Có yêu cầu đang chờ xác minh. <button type="button" className="underline" onClick={()=>setReload(v=>v+1)}>Đọc lại trạng thái đã lưu</button></p>}
        {!data&&!error&&!readError&&<p role="status">Đang đọc danh sách cảnh…</p>}
        {ids.map(id=>{
            const clip=data?.scenes.find(s=>s.id===id);
            const qc=report.scenes?.find(s=>s.id===id);
            const videoQc=clipReport.data?.scenes.find(s=>s.id===id);
            const standard=continuity.data?.scenes.find(s=>s.id===id);
            const open=expanded===id;
            const base="runs/"+run.runId+"/";
            const video=base+"03_production/clips_raw/"+id+"_muse_raw.mp4";
            return <div key={id} className="mt-2 border-t border-border pt-2">
                <button type="button" aria-expanded={open} onClick={()=>setExpanded(open?undefined:id)}
                    className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 rounded-md p-2 text-left hover:bg-muted">
                    <strong>{id}</strong>
                    <span className="mr-auto text-xs">{clip?.skipped?.image ? "Ảnh đã bỏ qua · chưa đạt Gate 1" : qc ? sceneStatus(qc.status) : report.error ? "QC chưa xác định" : !report.scenes ? "Đang đọc QC…" : "Chưa có báo cáo QC từng cảnh"}</span>
                    {clip?.skipped?.video ? <span className="text-xs">Video đã bỏ qua · chưa đạt Gate 2</span> : videoQc && <span className="text-xs">Gate 2: {sceneStatus(videoQc.status)}</span>}
                    {!clip?.skipped?.image&&qc?.score!=null&&<span>{qc.score}/100</span>}
                    {qc?.attempts!=null&&<span className="text-xs">Sửa: {qc.attempts}</span>}
                    <span className="text-xs text-muted-foreground">{open?"Thu gọn":"Chi tiết"}</span>
                </button>
                {open && <div className="px-2 pb-2">
                    {qc && <div>{clip?.skipped?.image && <p className="text-xs">QC của bản trước:</p>}<SceneDetails key={id+":"+qc.version} run={run} report={qc}/></div>}
                    {standard ? <ContinuityDetails run={run} entry={standard}/> : continuity.missing && <p className="mt-2 text-xs text-muted-foreground">Chưa có báo cáo ảnh chuẩn cho lượt chạy này.</p>}
                    <SceneRepairButtons row={clip} id={id} busy={busy}
                        uncertain={unknown && command.current?.revision===data?.revision ? command.current : undefined}
                        onRepair={action=>void repair(id,action)}/>
                    {clip && (["image","video"] as const).map(media=><SceneRecoveryButtons key={media} row={clip} media={media} busy={busy}
                        pending={recoveryCommand.current?.revision===data?.revision?recoveryCommand.current:undefined}
                        onAction={action=>void recover(id,media,action)}/>)}
                    {clip?.recovery?.image && <MediaRecoveryDetails kind="image" recovery={clip.recovery.image}/>}
                    {clip?.recovery?.video && <MediaRecoveryDetails kind="video" recovery={clip.recovery.video}/>}
                    {videoQc && <div className="mt-3 border-t border-border pt-2 text-xs">{clip?.skipped?.video && <p>QC của bản trước:</p>}<ClipDetails run={run} entry={videoQc}/></div>}
                    {clip && <div className="mt-3 space-y-2 border-t border-border pt-2 text-xs">
                        <div>Video · {sceneStatus(clip.status)} {clip.bytes>0 && "· "+(clip.bytes/1048576).toFixed(1)+" MB"}</div>
                        {clip.bytes>0 && <>
                            <video controls preload="metadata" className="max-h-64 max-w-full rounded-md" src={swarmFileUrl(run.projectId,video,{v:data?.revision})}/>
                            <a className="block break-all underline" target="_blank" rel="noreferrer" href={swarmFileUrl(run.projectId,video)}>{video}</a>
                        </>}
                        {editable && run.mode==="auto" && qc?.status!=="locked" && <p>Chấm lại Gate 1 để xác nhận ảnh nguồn trước khi quay lại video.</p>}
                        <div className="flex flex-wrap items-center gap-2">
                            {clip.versions.map(v=><div key={v} className="flex items-center gap-1">
                                <Button size="sm" disabled={busy||unknown||!editable||repairHeld(clip,"repair_video")||v===clip.selected} variant={v===clip.selected?"default":"outline"} onClick={()=>void change(id,v)}>V{v}</Button>
                                {v!==clip.selected && <a className="underline" target="_blank" rel="noreferrer" href={swarmFileUrl(run.projectId,base+"versions/"+id+"/v"+v+"/clip.mp4")}>Xem V{v}</a>}
                            </div>)}

                        </div>
                    </div>}
                </div>}
            </div>;
        })}
    </section>;
}

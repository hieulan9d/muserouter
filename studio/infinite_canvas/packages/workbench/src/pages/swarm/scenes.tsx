import {useState,useEffect} from "react";
import {Button} from "@infinite-canvas/plugin-sdk/ui/button";
import {inspectScenes,type SceneInventory,type SwarmRun} from "@workbench/services/api/swarm";

export function Scenes({run,refresh}:{run:SwarmRun;refresh:()=>Promise<void>}){
    const [data,setData]=useState<SceneInventory>();
    const [busy,setBusy]=useState(false);
    const [error,setError]=useState("");
    useEffect(()=>{
        let current=true;
        const read=()=>void inspectScenes(run.projectId,run.runId).then(d=>{if(current)setData(d)}).catch(e=>{if(current)setError(String(e))});
        read();
        const timer=run.status==="running"?window.setInterval(read,5000):undefined;
        return ()=>{current=false;clearInterval(timer)};
    },[run.projectId,run.runId,run.status,run.revision]);
    if(!data?.scenes.length)return error?<p>{error}</p>:null;
    const editable=["completed","failed","paused"].includes(run.status);
    const change=async(scene:string,version?:number)=>{
        if(!window.confirm((version?"Chọn V"+version:"Chuẩn bị quay lại")+" cho "+scene+"? Bản cũ sẽ được giữ. Hậu kỳ và QC cần chạy lại. Chưa gọi AI cho đến khi bạn tiếp tục."))return;
        setBusy(true);setError("");
        try{
            await inspectScenes(run.projectId,run.runId,{revision:data.revision,commandId:crypto.randomUUID(),scene,action:version?"select":"retake",version});
            await refresh();setData(await inspectScenes(run.projectId,run.runId));
        }catch(e){setError(String(e))}finally{setBusy(false)}
    };
    return <details className="rounded-xl border border-border bg-card p-4 text-sm">
        <summary className="cursor-pointer font-medium">Phiên bản cảnh · {data.scenes.filter(s=>s.bytes).length}/{data.scenes.length} tệp</summary>
        {error&&<p role="alert" className="text-destructive">{error}</p>}
        {data.scenes.map(s=><div key={s.id} className="mt-3 flex flex-wrap items-center gap-2">
            <strong>{s.id}</strong><span className="mr-auto text-xs text-muted-foreground">{s.status} · {(s.bytes/1048576).toFixed(1)} MB</span>
            {s.versions.map(v=><Button key={v} size="sm" disabled={busy||!editable||v===s.selected} variant={v===s.selected?"default":"outline"} onClick={()=>void change(s.id,v)}>V{v}</Button>)}
            {editable&&<Button variant="outline" size="sm" disabled={busy||s.status==="remote_submitted"} onClick={()=>void change(s.id)}>Tạo phiên bản mới</Button>}
        </div>)}
    </details>;
}

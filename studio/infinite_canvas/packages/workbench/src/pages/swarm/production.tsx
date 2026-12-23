import {useEffect,useState} from "react";
import {LocalAudio} from "./local-audio";
import {Button} from "@infinite-canvas/plugin-sdk/ui/button";
import {swarmFileUrl,askDirector,productionBook,type SwarmProject,type SwarmRun,type ProductionBook} from "@workbench/services/api/swarm";

const field="rounded-lg border border-border bg-background px-3 py-2 text-sm min-w-0";
export function Production({project,openRun,run,expanded,onReferences}:{onReferences:(brief:string)=>void;expanded?:boolean;project:SwarmProject;openRun:(id:string)=>Promise<void>;run:SwarmRun|null}){
    const [data,setData]=useState<ProductionBook>();
    const [busy,setBusy]=useState(false);
    const [error,setError]=useState("");
    const [brief,setBrief]=useState("");
    const [count,setCount]=useState(3);
    const [seconds,setSeconds]=useState(60);
    const [query,setQuery]=useState("");
    const [confirmed,setConfirmed]=useState("");
    const [history,setHistory]=useState<string[]>([]);
    const consult=async()=>{
        setBusy(true);setError("");
        try{
            const draft=await askDirector(project.id,brief,history.slice(-6));
            setHistory(prev=>[...prev,brief,draft.reply]);
            setBrief(draft.brief);setCount(draft.count);setSeconds(draft.seconds);
        }catch(e){setError(String(e))}finally{setBusy(false)}
    };
    const scenes=Math.ceil(seconds/10);
    useEffect(()=>{
        let current=true;
        productionBook(project.id).then(v=>{if(current)setData(prev=>prev&&prev.revision>v.revision?prev:v);}).catch(e=>{if(current)setError(String(e))});
        return ()=>{current=false};
    },[project.id,project.projectData?.characters.length,run?.currentStepId,run?.status,run?.runId]);
    const send=async(payload:Record<string,unknown>)=>{
        if(!data||busy)return;
        setBusy(true);setError("");
        try{
            const v=await productionBook(project.id,{...payload,projectId:project.id,commandId:crypto.randomUUID(),revision:data.revision});
            setData(v);setConfirmed("");
            if(payload.action==="sample"||payload.action==="release"){
                const ep=v.plans.find(p=>p.id===payload.planId)?.episodes[payload.action==="sample"?0:1];
                if(ep?.runId)await openRun(ep.runId);
            }
        }catch(e){
            setError(String(e));setData(await productionBook(project.id).catch(()=>data));
        }finally{setBusy(false)}
    };
    return <details open={expanded||undefined} className="rounded-2xl border border-border bg-card p-4 text-sm">
        <summary className="cursor-pointer font-semibold">Trung tâm sản xuất · {data?.series||project.name} · {data?.plans.length??0} kế hoạch</summary>
        {error&&<p className="my-3 text-destructive" role="alert">{error}</p>}
        {data&&<div className="mt-4 grid gap-4">
            {project.packId==="nam-drama-muse-v52"&&<LocalAudio key={project.id} projectId={project.id}/>}
            <form className="grid gap-3" onSubmit={e=>{e.preventDefault();void send({action:"plan",brief,count,seconds})}}>
                <div aria-live="polite" className="max-h-52 space-y-2 overflow-auto">{history.map((text,i)=>
                    <p key={i} className={i%2?"rounded-xl bg-primary/10 p-3":"p-2"}><strong>{i%2?"Muse Director":"Bạn"}</strong> · {text}</p>)}</div>
                <label htmlFor="batch-prompt" className="font-medium">Lập kế hoạch nhiều tập</label>
                <textarea id="batch-prompt" required maxLength={3000} rows={3} className={field} placeholder="Ví dụ 20 tập, mỗi tập 1 phút, giữ nguyên nhân vật và chuyển bối cảnh về thành phố." value={brief}
                    onChange={e=>{
                        const text=e.target.value;setBrief(text);
                        const n=text.match(/(\d+)\s*tập/i),t=text.match(/(\d+)\s*(phút|giây)/i);
                        if(n)setCount(+n[1]);
                        if(t)setSeconds(+t[1]*(t[2].toLowerCase()==="phút"?60:1));
                    }}/>
                <div className="flex flex-wrap items-center gap-3">
                    <label>Số tập <input className={field+" w-20"} type="number" min={1} max={100} value={count} onChange={e=>setCount(+e.target.value)}/></label>
                    <label>Giây mỗi tập <input className={field+" w-20"} type="number" min={1} max={120} value={seconds} onChange={e=>setSeconds(+e.target.value)}/></label>
                    <span className="text-muted-foreground">Dự kiến {scenes} cảnh/tập · {count*scenes} cảnh · tối đa 10 giây/clip</span>
                    <Button type="button" variant="outline" disabled={busy||!brief.trim()} onClick={()=>void consult()}>Lập nháp với Muse Director · dùng API</Button>
                    <Button type="button" variant="outline" disabled={busy||!brief.trim()} onClick={()=>onReferences(brief)}>Tạo và lưu ảnh tham chiếu từ mô tả</Button>
                    <Button type="submit" disabled={busy||!brief.trim()}>Lưu kế hoạch · chưa gọi AI</Button>
                </div>
            </form>
            <details className="rounded-xl border border-border p-3">
                <summary className="cursor-pointer font-medium">Series và ghi nhớ theo tập · {data.changes.length}</summary>
                <form className="my-3 flex flex-wrap gap-2" onSubmit={e=>{e.preventDefault();void send({action:"series",series:new FormData(e.currentTarget).get("series")})}}>
                    <input name="series" aria-label="Tên series" defaultValue={data.series} placeholder="Tên series (tùy chọn)" className={field}/>
                    <Button disabled={busy} variant="outline">Lưu tên series</Button>
                </form>
                {data.linked.length>0&&<form className="mb-3 flex flex-wrap items-center gap-2" onSubmit={e=>{
                    e.preventDefault();const f=new FormData(e.currentTarget);
                    void send({action:"inherit",sourceId:f.get("sourceId"),episode:Number(f.get("episode")),from:Number(f.get("from"))})
                }}>
                    <select className={field} name="sourceId" aria-label="Dự án cùng series">{data.linked.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select>
                    <label>Tập nguồn <input className={field+" w-20"} type="number" min={1} name="episode" defaultValue={1}/></label>
                    <label>Áp dụng từ tập <input className={field+" w-20"} type="number" min={1} name="from" defaultValue={1}/></label>
                    <Button variant="outline" disabled={busy}>Nhập cốt truyện để duyệt</Button>
                </form>}
                <form className="flex flex-wrap items-center gap-2" onSubmit={e=>{
                    e.preventDefault();const f=new FormData(e.currentTarget);
                    void send({action:"memory",entry:{from:Number(f.get("from")),agentId:f.get("agentId")||undefined,source:f.get("source"),field:f.get("field"),value:f.get("value"),approved:f.has("approved")}})
                }}>
                    <label>Từ tập <input className={field+" w-20"} name="from" type="number" min={1} defaultValue={1}/></label>
                    <select className={field} aria-label="Phạm vi" name="agentId"><option value="">Cốt truyện dự án</option>{project.workflow?.agents.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select>
                    <input className={field} required name="field" aria-label="Thuộc tính" placeholder="Linh · Trang phục"/>
                    <input className={field} name="value" aria-label="Nội dung" placeholder="Áo trắng (để trống để gỡ)"/>
                    <input className={field} name="source" required aria-label="Nguồn" placeholder="Nguồn, ví dụ T5 cảnh 2"/>
                    <label><input type="checkbox" name="approved"/> Đã duyệt</label><Button disabled={busy}>Ghi nhớ</Button>
                </form>
                <p className="my-2 text-xs text-muted-foreground">Cập nhật cùng thuộc tính để thay đổi từ tập đã chọn. Đặt cùng tên series để nhập cốt truyện giữa các dự án. Ghi nhớ riêng của nhân viên không được nhập.</p>
                {data.changes.map((c,i)=><p key={i}>Tập {c.from} · {c.agentId||"Chung"} · {c.field} — {c.value||"Đã gỡ"} · {c.source} · {c.approved?"Đã duyệt":"Tạm tính"}
                    {!c.approved&&<Button size="sm" variant="outline" disabled={busy} onClick={()=>void send({action:"memory",entry:{...c,approved:true}})}>Duyệt</Button>}
                    {c.approved&&<Button size="sm" variant="ghost" disabled={busy} onClick={()=>void send({action:"memory",entry:{...c,from:c.from,approved:true,source:"Khôi phục "+c.source.slice(0,140)}})}>Khôi phục giá trị</Button>}
                </p>)}
            </details>
            <details className="rounded-xl border border-border p-3">
                <summary className="cursor-pointer font-medium">Thư viện bối cảnh · {data.locations.length}</summary>
                <form className="mt-3 grid gap-2 sm:grid-cols-2" onSubmit={async e=>{
                    e.preventDefault();const f=new FormData(e.currentTarget);
                    const file=f.get("image") as File;
                    let image:string|undefined;
                    if(file?.size){
                        if(file.size>5*1024*1024){setError("Ảnh bối cảnh tối đa 5 MB");return}
                        image=await new Promise<string>((resolve,reject)=>{
                            const reader=new FileReader();
                            reader.onload=()=>resolve(String(reader.result));reader.onerror=()=>reject(reader.error);reader.readAsDataURL(file);
                        });
                    }
                    await send({action:"location",location:{id:crypto.randomUUID(),name:f.get("name"),layout:f.get("layout"),
                        props:f.get("props"),lighting:f.get("lighting"),from:Number(f.get("from")),until:Number(f.get("until")),scene:f.get("scene"),image}});
                }}>
                    <input className={field} aria-label="Tên bối cảnh" name="name" placeholder="Tên bối cảnh" required/>
                    <input className={field} aria-label="Ánh sáng" name="lighting" placeholder="Ánh sáng"/>
                    <input className={field} aria-label="Vị trí" name="layout" placeholder="Vị trí, hướng nhìn, chỗ ngồi"/>
                    <input className={field} aria-label="Đạo cụ" name="props" placeholder="Đạo cụ"/>
                    <label>Từ tập <input className={field+" w-20"} name="from" type="number" min={1} defaultValue={1}/></label>
                    <label>Đến tập <input className={field+" w-20"} name="until" type="number" min={1} defaultValue={1}/></label>
                    <input className={field} aria-label="Cảnh áp dụng" name="scene" placeholder="Cảnh, ví dụ S01 (trống cho toàn tập)"/>
                    <input className={field} name="image" aria-label="Ảnh bối cảnh" type="file" accept="image/jpeg,image/png,image/webp"/>
                    <Button disabled={busy}>Lưu cho các tập mới</Button>
                </form>
                {data.locations.map(l=><div className="mt-2 flex items-center gap-3" key={l.id}>
                    {l.image&&<img className="h-14 rounded-lg" alt={l.name} src={swarmFileUrl(project.id,"project_data/locations/"+l.image)}/>}
                    <p>{l.name} · T{l.from}–{l.until} {l.scene} · {[l.lighting,l.layout,l.props].filter(Boolean).join(" · ")}</p>
                </div>)}
            </details>
            {data.plans.length>0&&<input className={field} placeholder="Tìm trong kế hoạch" aria-label="Tìm kế hoạch" value={query} onChange={e=>setQuery(e.target.value)}/>}
            {data.plans.filter(p=>p.brief.toLowerCase().includes(query.toLowerCase())).map(p=>{
                const pilot=p.episodes[0];
                const action=pilot.runId?"release":"sample";
                const canLaunch=!pilot.runId||(pilot.status==="completed"&&p.count>1&&!p.episodes[1].runId);
                return <article key={p.id} className="space-y-3 rounded-xl border border-border p-3">
                    <strong>{p.count} tập × {p.seconds} giây · {p.scenes*p.count} cảnh dự kiến</strong>
                    <p className="whitespace-pre-wrap">{p.brief}</p>
                    <div className="flex max-h-36 flex-wrap gap-1 overflow-auto">{p.episodes.map(ep=><button key={ep.number} disabled={!ep.runId} className="rounded bg-muted px-2 py-1 text-xs enabled:hover:text-primary disabled:text-muted-foreground" onClick={()=>ep.runId&&void openRun(ep.runId)}>
                        T{ep.number} · {ep.status==="draft"?"Chờ":ep.status}
                    </button>)}</div>
                    {canLaunch&&(confirmed===p.id?<div className="flex flex-wrap items-center gap-2">
                        <span>Thao tác này dùng hạn mức AI cho {action==="sample"?1:p.count-1} tập.</span>
                        <Button disabled={busy} onClick={()=>void send({action,planId:p.id})}>Xác nhận chạy</Button>
                        <Button variant="outline" onClick={()=>setConfirmed("")}>Quay lại</Button>
                    </div>:<Button disabled={busy} onClick={()=>setConfirmed(p.id)}>{action==="sample"?"Chạy riêng tập mẫu":"Duyệt mẫu và chạy các tập còn lại"}</Button>)}
                </article>;
            })}
        </div>}
    </details>;
}

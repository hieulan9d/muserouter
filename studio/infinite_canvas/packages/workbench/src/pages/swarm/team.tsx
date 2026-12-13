import {lazy,Suspense,useState} from "react";
import {Button} from "@infinite-canvas/plugin-sdk/ui/button";
import type {SwarmProject,SwarmRun} from "@workbench/services/api/swarm";

const Office=lazy(()=>import("./office"));

function face(key:string) {
    let hash=17;
    for (const ch of key) hash=(hash*31+ch.charCodeAt(0))>>>0;
    const hue=hash%360;
    return <svg aria-hidden="true" viewBox="0 0 64 64" width="54" height="54" className="shrink-0">
        <rect width="64" height="64" rx="20" fill={"hsl("+hue+" 54% 81%)"}/>
        <path d="M9 64Q10 44 32 44T55 64" fill={"hsl("+hue+" 53% 40%)"}/>
        <rect x="11" y="8" width="42" height={hash%2?44:36} rx="17" fill="#302638"/>
        <rect x="14" y="15" width="36" height="33" rx="15" fill="#ffdbb8"/>
        <path d={hash%3?"M11 29Q9 5 32 7Q53 5 53 30L38 17Q32 24 11 29":"M12 24Q12 5 32 6T52 24H34L31 17L29 24Z"} fill="#302638"/>
        <g fill="#302638"><circle cx="24" cy="32" r="2.3"/><circle cx="40" cy="32" r="2.3"/></g>
        {hash%2===1&&<g fill="none" stroke="#463451" strokeWidth="1.6"><circle cx="24" cy="32" r="6"/><circle cx="40" cy="32" r="6"/><path d="M30 32h4"/></g>}
        <path d="M29 40q3 3 6 0" fill="none" stroke="#9d4d47" strokeWidth="1.6" strokeLinecap="round"/>
    </svg>;
}

export function Team({project,run,save}:{project:SwarmProject;run:SwarmRun|null;save:(names:Record<string,string>)=>Promise<void>}) {
    const agents=project.workflow?.agents??[];
    const [selected,select]=useState("");
    const [showOffice,setShowOffice]=useState(false);
    const [busy,setBusy]=useState(false);
    const [error,setError]=useState("");
    const member=agents.find(a=>a.id===selected);
    const profile=member?.profile;
    const steps=run?.projectId===project.id?run.steps:[];
    return <section className="rounded-2xl border border-border bg-card p-4">
        <div className="mb-3 flex items-center justify-between"><h3 className="font-semibold">Đội ngũ · {agents.length}</h3>
        <Button variant="outline" type="button" aria-pressed={showOffice} onClick={()=>setShowOffice(v=>!v)}>{showOffice?"Chế độ nhẹ":"Văn phòng 3D"}</Button>
        <span className="text-xs text-muted-foreground">{run?.projectId===project.id?run.title:"Chưa chọn tập"}</span></div>
        {showOffice&&<Suspense fallback={<p>Đang tải phòng…</p>}><Office agents={agents} run={run?.projectId===project.id?run:null} select={select}/></Suspense>}
        <div className="grid gap-2" style={{gridTemplateColumns:"repeat(auto-fit,minmax(min(100%,205px),1fr))"}}>
        {agents.map(a=>{
            const owned=steps.filter(s=>s.agentId===a.id);
            const task=owned.find(s=>s.status==="running"||s.status==="waiting_gate")??owned.filter(s=>s.status!=="pending").at(-1);
            const label=task?.status==="running"&&run?.status==="running"?"Đang làm":task?.status==="waiting_gate"?"Chờ duyệt":task?.status==="failed"?"Cần xử lý":task?.status==="completed"?"Đã xong":"Sẵn sàng";
            return <button key={a.id} data-agent-id={a.id} type="button" aria-pressed={selected===a.id} onClick={()=>{select(selected===a.id?"":a.id);setError("")}}
                className="flex min-w-0 items-center gap-3 rounded-xl border border-border p-2 text-left hover:bg-muted aria-pressed:border-primary aria-pressed:bg-primary/5">
                {face(a.profile?.avatar?.model?.match(/^builtin:chibi-\d+$/)?.[0]??a.id+a.role)}
                <span className="min-w-0"><strong className="block truncate text-sm">{a.name}</strong>
                <span className="block truncate text-xs text-muted-foreground" title={a.role}>{a.role||a.id}</span>
                <span className="text-xs font-medium text-primary">{label}</span></span>
            </button>;
        })}
        </div>
        {member&&<div key={member.id} className="mt-3 space-y-2 rounded-xl bg-muted/50 p-4 text-sm">
            <strong>{member.name} · {member.role||member.id}</strong>
            <p>{[...(profile?.personality??[]),...(profile?.specialties??[])].join(" · ")}</p>
            <p>{profile?.workingStyle}</p>
            {profile?.reportsTo&&<p>Báo cáo cho {agents.find(a=>a.id===profile.reportsTo)?.name}</p>}
            <p>{project.workflow?.steps.filter(s=>s.agentId===selected).map(s=>s.name||s.id).join(" · ")||"Không phụ trách bước riêng"}</p>
            {steps.filter(s=>s.agentId===selected).map(s=><details key={s.stepId}><summary className="cursor-pointer">{s.name} · {s.artifacts?.length??0} kết quả</summary>
                <pre className="max-h-44 overflow-auto whitespace-pre-wrap text-xs">{s.logs?.join("\n")}</pre></details>)}
            <form className="flex flex-wrap items-end gap-2" onSubmit={async e=>{
                e.preventDefault();const name=String(new FormData(e.currentTarget).get("name")??"").trim();
                setBusy(true);setError("");
                try{await save({...project.teamNames,[selected]:name})}catch(err){setError(String(err))}finally{setBusy(false)}
            }}>
                <label className="flex flex-col gap-1 text-xs">Tên riêng trong dự án
                    <input className="rounded-lg border border-border bg-background p-2 text-sm" name="name" placeholder="Để trống để dùng tên gốc" defaultValue={project.teamNames?.[selected]} maxLength={80}/>
                </label><Button type="submit" disabled={busy}>Lưu tên</Button>
            </form>{error&&<p role="alert">{error}</p>}
        </div>}
    </section>;
}

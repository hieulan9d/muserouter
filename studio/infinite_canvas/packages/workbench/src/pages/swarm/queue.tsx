import {useCallback,useEffect,useState} from "react";
import {Button} from "@infinite-canvas/plugin-sdk/ui/button";

type Row={projectId:string;project:string;id:string;title:string;status:string;step?:string;agent?:string;priority?:number;done:number;total:number};
const labels:Record<string,string>={running:"Đang chạy",paused:"Tạm dừng",interrupted:"Gián đoạn",waiting_gate:"Chờ duyệt",failed:"Lỗi",completed:"Hoàn tất",cancelled:"Đã hủy",queued:"Xếp hàng"};
export function Queue({open}:{open:(project:string,id:string)=>void}){
    const [rows,setRows]=useState<Row[]>([]);
    const [query,setQuery]=useState("");
    const [filter,setFilter]=useState("");
    const [paused,setPaused]=useState(false);
    const [offline,setOffline]=useState(false);
    const refresh=useCallback(async()=>{
        try{
            const res=await fetch("/api/swarm/queue",{cache:"no-store"});
            if(!res.ok)throw Error();
            const data=await res.json();
            setPaused(data.paused);setRows(data.rows);setOffline(false);
        }catch{setOffline(true)}
    },[]);
    useEffect(()=>{void refresh();const id=setInterval(()=>void refresh(),6000);return()=>clearInterval(id)},[refresh]);
    return <section className="space-y-3 rounded-xl border border-border bg-card p-4 text-sm">
        <div className="flex flex-wrap items-center gap-2">
            <strong className="mr-auto">Hàng đợi toàn Studio</strong>
            <input type="search" className="rounded-md border border-border bg-background px-2 py-1" aria-label="Tìm theo dự án hoặc tập" placeholder="Tên dự án hoặc tập" value={query} onChange={e=>setQuery(e.target.value)}/>
            <select className="rounded-md border border-border bg-background px-2 py-1" aria-label="Trạng thái lượt chạy" value={filter} onChange={e=>setFilter(e.target.value)}>
                <option value="">Tất cả trạng thái</option>{Object.entries(labels).map(([k,v])=><option value={k} key={k}>{v}</option>)}
            </select>
            <Button variant="outline" disabled={offline} onClick={async()=>{
                try{
                    const res=await fetch("/api/swarm/queue/pause",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({paused:!paused})});
                    if(!res.ok)throw Error();
                    await refresh();
                }catch{setOffline(true)}
            }}>{paused?"Cho phép cấp việc mới":"Dừng cấp việc mới"}</Button>
        </div>
        {offline&&<p role="alert">Mất kết nối. Dữ liệu có thể đã cũ.</p>}
        {paused&&<p>Studio đang ngừng cấp việc. Bước đã gửi có thể vẫn chạy. Khi mở lại, hãy chọn tiếp tục từng tập.</p>}
        <div className="max-h-60 space-y-1 overflow-auto">
            {rows.filter(r=>(!filter||r.status===filter)&&(r.project+" "+r.title).toLowerCase().includes(query.toLowerCase())).map(r=>
                <button type="button" className="flex w-full flex-wrap items-center gap-2 rounded-lg bg-muted/40 p-2 text-left hover:bg-muted" key={r.projectId+r.id} onClick={()=>open(r.projectId,r.id)}>
                    <span className="mr-auto">{r.project} · {r.title}</span><span className="text-xs text-muted-foreground">{r.agent} {r.step} · {r.done}/{r.total} bước</span>
                    <span className="text-xs font-medium text-primary">{labels[r.status]||r.status}</span>
                </button>)}
        </div>
    </section>
}

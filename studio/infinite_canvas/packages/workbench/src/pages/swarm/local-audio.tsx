import {useEffect,useState} from "react";
import {Button} from "@infinite-canvas/plugin-sdk/ui/button";
import {swarmAudio,swarmFileUrl,uploadSwarmInput,type V52Audio} from "@workbench/services/api/swarm";

const field="rounded-lg border border-border bg-background px-2 py-1 text-sm min-w-0";
const labels={music:"Nhạc xuyên cảnh",sfx:"Hiệu ứng",dialogue:"Thoại gốc",voice:"Giọng mẫu",performance:"Diễn xuất"};
type Kind=keyof typeof labels;
const filename=(digest:string,kind:Kind)=>"mix_"+digest+(kind==="performance"?".mp4":".wav");

export function LocalAudio({projectId}:{projectId:string}){
    const [data,setData]=useState<V52Audio>();
    const [kind,setKind]=useState<Kind>("music");
    const [busy,setBusy]=useState(false);
    const [mode,chooseMode]=useState<"storyboard"|"direct"|"continuation"|"hybrid">("storyboard");
    const [message,setMessage]=useState("");
    const [dirty,setDirty]=useState(false);
    const library=kind==="voice"||kind==="performance";
    const profile=data?.profile;
    useEffect(()=>{
        let active=true;
        swarmAudio(projectId).then(value=>{if(active)setData(value);}).catch(e=>{if(active)setMessage(String(e));});
        return ()=>{active=false;};
    },[projectId]);
    function update(changes:Partial<V52Audio["profile"]>){
        if(!data)return;
        setData({...data,profile:{...data.profile,...changes}});
        setDirty(true);setMessage("");
    }
    async function save(next:V52Audio){
        const saved=await swarmAudio(projectId,next);
        setData(saved);setDirty(false);
        setMessage("Đã lưu cho lượt mới. Các lượt đã chụp dữ liệu không bị sửa.");
    }
    async function submit(form:HTMLFormElement){
        if(!data||busy)return;
        setBusy(true);setMessage("");
        try{
            const fields=new FormData(form);
            const file=fields.get("file");
            const text=(key:string)=>String(fields.get(key)??"").trim();
            if(!(file instanceof File)||!file.size||file.size>32*1024*1024)throw Error("Mỗi tệp tối đa 32 MiB.");
            const character=text("character");
            if((library||kind==="dialogue")&&!character)throw Error("Cần nhân vật.");
            if(!crypto.subtle)throw Error("Mở Studio qua localhost hoặc HTTPS để xác minh tệp.");
            const bytes=await file.arrayBuffer();
            const sha256=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),b=>b.toString(16).padStart(2,"0")).join("");
            const url=await new Promise<string>((resolve,reject)=>{
                const reader=new FileReader();
                reader.onload=()=>resolve(String(reader.result));
                reader.onerror=()=>reject(Error("Không thể đọc tệp."));
                reader.readAsDataURL(file);
            });
            const p=data.profile;
            const next={...p};
            if(kind==="voice"||kind==="performance"){
                const scenes=fields.get("authorizeMuse")==="on" ? text("scenes").split(/[,\s]+/).filter(Boolean) : [];
                if(fields.get("authorizeMuse")==="on" && !scenes.length)throw Error("Cần mã cảnh được phép gửi tệp.");
                next.library=[...p.library,{kind,character,sha256,authorized:true,...(scenes.length?{scenes}:{})}];
            }else{
                next.tracks=[...p.tracks,{kind,sha256,offset_sec:Number(text("offset")),db:Number(text("db")),
                    ...(kind==="music"?{}:{scene:text("scene")}),...(kind==="dialogue"?{character,line:text("line")}:{})}];
            }
            await uploadSwarmInput(projectId,filename(sha256,kind),url);
            await save({...data,profile:next});
            form.reset();
        }catch(e){setMessage(String(e));}finally{setBusy(false);}
    }
    return <details className="rounded-lg border border-border p-3">
        <summary className="cursor-pointer font-medium">Âm thanh V52 · {profile?.tracks.length??0} bản gốc · {profile?.library.length??0} mẫu</summary>
        <p role="status" className="mt-2 break-words">{message}</p>
        {profile&&data&&<fieldset disabled={busy} className="mt-2 grid min-w-0 gap-3">
            <p>Áp dụng cho Auto → FFmpeg ở lượt mới. Ghép bản thu, không đồng bộ khẩu hình. Thoại gốc thay toàn bộ tiếng Muse của cảnh đó. Giọng mẫu/video để trống mã cảnh sẽ chỉ lưu cục bộ. Chỉ các cảnh đã cho phép mới được dùng mẫu.
                Không bỏ tệp hoặc đổi model khi Router chưa xác minh tổ hợp.</p>
            <div className="flex flex-wrap items-center gap-3">
                <select className={field} aria-label="Cách trộn" value={profile.mode}
                    onChange={e=>update({mode:e.target.value as typeof profile.mode})}>
                    <option value="hybrid">Kết hợp Muse + FFmpeg</option>
                    <option value="recorded">Thu đủ các câu thoại</option>
                    <option value="muse" disabled={Boolean(profile.tracks.length)}>Chỉ tiếng Muse (bỏ bản gốc trước)</option>
                </select>
                <label><input type="checkbox" checked={profile.show_cta} onChange={e=>update({show_cta:e.target.checked})}/> Hiện câu hỏi cuối phim</label>
                <Button type="button" disabled={!dirty} onClick={()=>{
                    setBusy(true);save(data).catch(e=>setMessage(String(e))).finally(()=>setBusy(false));
                }}>Lưu thay đổi</Button>
            </div>
            {[...profile.tracks,...profile.library].map((item,index)=>{
                const src=swarmFileUrl(projectId,"inputs/"+filename(item.sha256,item.kind));
                return <div key={index+item.sha256} className="flex flex-wrap items-center gap-2">
                    <strong>{labels[item.kind]} · {item.character} · {item.sha256.slice(0,8)}</strong>
                    {"db" in item?<span>{item.scene} +{item.offset_sec}s · {item.db} dB {item.line}</span>:
                        <label>Cảnh được phép gửi (trống: giữ cục bộ)
                            <input className={field} defaultValue={item.scenes?.join(", ")??""} onBlur={e=>{
                                const scenes=e.currentTarget.value.trim().split(/[,\s]+/).filter(Boolean);
                                if(scenes.join(",")!==(item.scenes??[]).join(","))
                                    update({library:profile.library.map(row=>row===item?{...row,scenes}:row)});
                            }}/>
                        </label>}
                    {item.kind==="performance"?<video controls preload="none" className="max-h-32 max-w-full" src={src}/>:
                        <audio className="max-w-full" controls preload="none" src={src}/>}
                    <Button type="button" variant="outline" onClick={()=>update("db" in item?
                        {tracks:profile.tracks.filter(row=>row!==item)}:{library:profile.library.filter(row=>row!==item)})}>Gỡ khỏi hồ sơ</Button>
                </div>;
            })}
            <form className="grid gap-2" onSubmit={e=>{e.preventDefault();void submit(e.currentTarget);}}>
                <select className={field} value={kind} aria-label="Loại tệp" onChange={e=>setKind(e.target.value as Kind)}>
                    {Object.entries(labels).map(([key,label])=><option key={key} value={key}>{label}</option>)}
                </select>
                <input key={kind} aria-label="Tệp cục bộ" type="file" name="file" required accept={kind==="performance"?".mp4":".wav"}/>
                <p>{kind==="performance"?"MP4":"WAV PCM đơn/kép, 8–96 kHz, tối đa 120 giây"} · 32 MiB/tệp</p>
                {!library&&kind!=="music"&&<input name="scene" aria-label="Mã cảnh" className={field} placeholder="Mã cảnh, ví dụ S02" required/>}
                {(library||kind==="dialogue")&&<input name="character" className={field} placeholder="Nhân vật (đúng speaker)" aria-label="Nhân vật" required/>}
                {kind==="dialogue"&&<input name="line" className={field} placeholder="Câu thoại khớp nguyên văn kịch bản" aria-label="Câu thoại" required/>}
                {!library&&<div className="flex flex-wrap gap-3">
                    <label>Giây từ đầu {kind==="music"?"phim":"cảnh"} <input className={field} type="number" step=".001" min={0} max={120} defaultValue={0} name="offset" required/></label>
                    <label>dB <input key={kind} className={field} type="number" step=".1" min={-60} max={6} defaultValue={kind==="dialogue"?0:-18} name="db" required/></label>
                </div>}
                {library&&<div className="grid gap-2">
                    <label>Mã cảnh được dùng (ví dụ S01, S03) <input name="scenes" className={field}/></label>
                    <label><input name="authorizeMuse" type="checkbox"/> Cho phép gửi mẫu này tới Muse cho đúng các cảnh trên</label>
                </div>}
                <label><input type="checkbox" required/> Tôi được phép dùng tệp này</label>
                <Button type="submit" disabled={!library&&profile.mode==="muse"}>Thêm tệp và lưu hồ sơ</Button>
            </form>
            <details className="rounded-lg border border-border p-2">
                <summary>Chế độ video từng cảnh (Video 2)</summary>
                <p>Storyboard là mặc định. Direct/Nối tiếp vẫn phải duyệt ảnh khóa ở Gate 1 trước khi gửi.
                    Chỉ nối từ clip cùng dự án đã đạt Gate 2 và còn đủ biên nhận; chỉ ghi model/giới hạn sau preflight.</p>
                {(profile.shot_modes??[]).map(row=><div key={row.scene} className="flex flex-wrap gap-2">
                    <span>{row.scene} · {row.mode} {row.previous?"/ "+row.previous.runId+" · "+row.previous.scene:""}</span>
                    <Button type="button" variant="outline" onClick={()=>update({shot_modes:profile.shot_modes?.filter(s=>s!==row)})}>Trả về Storyboard</Button>
                </div>)}
                <form className="grid gap-2" onSubmit={e=>{
                    e.preventDefault();
                    const form=new FormData(e.currentTarget);
                    const scene=String(form.get("scene")).trim();
                    const runId=String(form.get("prevRun")??"").trim();
                    const previousScene=String(form.get("prevScene")??"").trim();
                    if((runId&&!previousScene)||(!runId&&previousScene)){setMessage("Cần nhập cả lượt và mã cảnh trước.");return;}
                    const rest=(profile.shot_modes??[]).filter(row=>row.scene!==scene);
                    update({shot_modes:mode==="storyboard"?rest:[...rest,{scene,mode,
                        ...(runId?{previous:{runId,scene:previousScene}}:{})}]});
                }}>
                    <input className={field} name="scene" aria-label="Cảnh đặt chế độ" placeholder="Mã cảnh (S01)" required/>
                    <select className={field} value={mode} aria-label="Chế độ cảnh" onChange={e=>chooseMode(e.target.value as typeof mode)}>
                        <option value="storyboard">Storyboard</option><option value="direct">Direct Video</option>
                        <option value="continuation">Nối tiếp</option><option value="hybrid">Hybrid</option>
                    </select>
                    {(mode==="continuation"||mode==="hybrid")&&<>
                        <input className={field} name="prevRun" aria-label="Lượt đã duyệt" placeholder="Mã lượt đã duyệt (run_…)" required={mode==="continuation"}/>
                        <input className={field} name="prevScene" aria-label="Cảnh đã duyệt" placeholder="Mã cảnh trước (S07)" required={mode==="continuation"}/>
                    </>}
                    <Button type="submit" variant="outline">Đặt chế độ, sau đó lưu thay đổi</Button>
                </form>
            </details>
        </fieldset>}
    </details>;
}

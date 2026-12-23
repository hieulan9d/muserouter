import {createHash} from "node:crypto";
import {mkdir, readFile, realpath} from "node:fs/promises";
import path from "node:path";
import {saveJson} from "./swarm-snapshot.js";

type Row = Record<string, unknown>;
type Ref = {id:string; path:string; sha256:string};
type Master = {status:"approved"|"needs_qc"|"missing"|"not_required"; path?:string; sha256?:string; sourceShot?:string; evidence?:string};
type Options = {
    referenceLimit?:4|10;
    targets?:ReadonlySet<string>;
    autoLayoutAnchors?:boolean;
    planLayoutDependencies?:boolean;
    create?:(candidate:{locationId:string;criteria:string})=>Promise<string>;
    review?:(candidate:{path:string;locationId:string;criteria:string})=>Promise<{approved:boolean;evidence:string}>;
};
const str = (x:unknown) => typeof x === "string" ? x.normalize("NFC").trim() : "";
const key = (x:unknown) => str(x).toLowerCase();
const ascii = (x:unknown) => key(x).normalize("NFD").replace(/\p{M}/gu,"").replace(/đ/g,"d");
function namedSubject(prompt:unknown,name:string) {
    // A cast list (name, age, ...) or an explicit pose is strong evidence. An eyeline,
    // a negative instruction or a name in a previous QC report is not.
    const id=ascii(name).replace(/[.*+?^{}$()|[\]\\]/g,"\\$&");
    if (!id) return false;
    const text=ascii(str(prompt).split(/\n|@director|\[Project references\]/i)[0]);
    return new RegExp("(?:^|[.;:]\\s*)"+id+"(?:,\\s*\\d{1,3}\\s*,|\\s+(?:is wearing|wears|stands|sits|is standing|is seated|is visible|dang mac|dang ngoi|dang dung)\\b)","u").test(text);
}
const row = (x:unknown):Row => x !== null && typeof x === "object" && !Array.isArray(x) ? x as Row : {};
const rows = (x:unknown) => Array.isArray(x) ? x.map(row) : [];
const names = (x:unknown) => (Array.isArray(x) ? x : [x]).map(str).filter(Boolean);
const candidateIsWide=(shot:Row) => /^(?:ws|ews|wide(?: master)?|establishing|master)$/i.test(str(shot.shot_size));
const hash = (x:string|Buffer) => createHash("sha256").update(x).digest("hex");
const fingerprint = (x:unknown) => hash(JSON.stringify(x));
const inside = (root:string,file:string) => {
    const rel = path.relative(root,file);
    if (!rel || rel === ".." || rel.startsWith(".."+path.sep) || path.isAbsolute(rel)) throw Error("Tham chiếu nằm ngoài lượt chạy.");
    return rel.split(path.sep).join("/");
};
async function json(file:string, fallback:unknown): Promise<unknown> {
    try { return JSON.parse(await readFile(file,"utf8")); }
    catch (e) { if ((e as NodeJS.ErrnoException).code === "ENOENT") return fallback; throw e; }
}
async function image(run:string,file:string) {
    if (!/\.(jpe?g|png|webp)$/i.test(file)) throw Error("Sai định dạng ảnh tham chiếu.");
    const source = await realpath(file);
    const relative = inside(run,source);
    const bytes = await readFile(source);
    if (!bytes.length) throw Error("Tệp tham chiếu trống.");
    return {path:relative,sha256:hash(bytes)};
}
function unique(profiles:Row[],id:string) {
    const found = profiles.filter(p=>[key(p.id),key(p.name)].includes(key(id)));
    if (found.length>1) throw Error("Tham chiếu trùng danh tính: "+id);
    return found[0];
}
function position(bp:Row,person:Row) {
    return Object.entries(row(bp.seat_lock)).find(([name])=>[key(person.name),key(person.id)].includes(key(name)))?.[1];
}

// Prop state persists across cuts. Only explicit script events can change it; a close-up is not a disappearance.
export function propTimeline(bp:Row,shots:Row[]) {
    const state = new Map<string,{id:string;after:string;holder:string;ref?:Ref}>();
    const registry = rows(bp.props);
    const reveal = str(bp.reveal_shot_id);
    const index = new Map(shots.map((s,i)=>[str(s.id),i]));
    if (reveal && !index.has(reveal)) throw Error("Cảnh tiết lộ không tồn tại: "+reveal);
    if (reveal && str(bp.reveal_prop) && !registry.some(p=>p.id===bp.reveal_prop))
        registry.push({id:bp.reveal_prop,first_shot:reveal});
    const first = new Map<string,number>();
    for (const p of registry) {
        const when = str(p.first_shot ?? p.reveal_shot_id);
        if (when && !index.has(when)) throw Error("Thiếu cảnh xuất hiện đạo cụ: "+when);
        if (str(p.id)) first.set(str(p.id),when ? index.get(when)! : 0);
    }
    return shots.map((s,i)=>{
        const changes = [...rows(bp.prop_continuity).filter(p=>p.shot_id===s.id),...rows(s.prop_continuity ?? s.props)];
        const visible = new Set<string>();
        const previous = new Map(state);
        for(const p of [...registry.filter(p=>first.get(str(p.id))===i),...changes]) {
            const id = str(p.id ?? p.prop_id ?? p.name);
            if (!id) continue;
            if ((first.get(id)??0)>i) {
                if(p.visible===false || p.offscreen===true) continue;
                throw Error(str(s.id)+": đạo cụ chưa được phép xuất hiện: "+id);
            }
            const old = state.get(id);
            const before = str(p.before);
            if (before && old?.after && key(before)!==key(old.after)) throw Error(str(s.id)+": sai trạng thái trước của "+id);
            const r = row(p.reference);
            if (p.removed===true) {state.delete(id);visible.delete(id);continue;}
            const ref = p.reference===undefined ? old?.ref : {id:"prop:"+id,path:str(r.path),sha256:str(r.sha256)};
            state.set(id,{id,after:str(p.after ?? p.state) || before || old?.after || "",
                holder:p.holder===undefined ? old?.holder??"" : str(p.holder),ref});
            if (p.visible===false || p.offscreen===true) visible.delete(id); else visible.add(id);
        }
        return [...state.values()].map(p=>({
            id:p.id, before:previous.get(p.id)?.after || str(changes.find(c=>c.id===p.id)?.before) || p.after,
            after:p.after,holder:p.holder, visible:visible.has(p.id),
            ...(visible.has(p.id) && p.ref ? {reference:p.ref} : {}),
        }));
    });
}

export async function bindSceneContinuity(imageRun:string,mediaRoot:string,locationRoot:string,runDir:string,options:Options={}) {
    const root=await realpath(runDir);
    const file=path.join(imageRun,"01_blueprint","episode_blueprint.json");
    const bp=row(await json(file,null));
    const shots=rows(bp.shots);
    const ids=shots.map(s=>str(s.id));
    if (!ids.length || ids.some(id=>!/^[\w-]+$/.test(id)) || new Set(ids).size!==ids.length)
        throw Error("Mã cảnh trống, trùng hoặc không hợp lệ.");
    const inputs=path.join(mediaRoot,"inputs");
    const cast=rows(await json(path.join(inputs,"cast.json"),[]));
    const locations=rows(await json(path.join(locationRoot,"locations.json"),[]));
    const reports=path.join(root,"04_qc_reports");
    const qc=rows(row(await json(path.join(reports,"scene_qc.json"),{})).scenes);
    const prior=rows(row(await json(path.join(imageRun,"01_blueprint","continuity.json"),
        await json(path.join(root,"01_blueprint","continuity.json"),{}))).scenes);
    const props=propTimeline(bp,shots);
    const limit=options.referenceLimit??4;
    const generated=new Map<string,{path:string;sha256:string}>();
    const output=[];
    const needsReview:string[]=[];
    const blocked:string[]=[];
    const baseline=shots.map(s=>str(s.location_image)||str(s.location_id)||str(s.location)||str(bp.setting));
    const cacheDir=path.join(reports,"master-scenes");
    const approvedWide=async (i:number):Promise<Master|undefined>=>{
        const candidates=[];
        for(let n=0;n<i;n++) {
            if (!baseline[i] || baseline[n]!==baseline[i] || options.targets?.has(ids[n])) continue;
            const shot=shots[n];
            if(!/^(ws|ews|wide(?: master)?|establishing|master)$/i.test(str(shot.shot_size)) && shot.is_master!==true) continue;
            if (props[n].some(p=>p.visible && !props[i].some(q=>q.visible && q.id===p.id && q.before===p.after))) continue;
            const matches=qc.filter(q=>q.id===ids[n]);
            const q=matches[0];
            if(matches.length!==1 || q.status!=="locked" || typeof q.score!=="number" || q.score<95 || q.score>100 ||
                !Array.isArray(q.findings) || q.findings.length || !new RegExp("^(?:versions/gate1-[a-f0-9-]+/revised/)?02_keyframes/kf_"+ids[n]+"\\.jpg$","i").test(str(q.imagePath))) continue;
            const ref=await image(root,path.resolve(root,str(q.imagePath))).catch(()=>null);
            if (ref && q.imageSha256===ref.sha256) candidates.push({...ref,status:"approved" as const,sourceShot:ids[n],score:q.score});
        }
        // Prefer the highest-quality version, with a deterministic digest tie-break, never directory order.
        return candidates.sort((a,b)=>b.score-a.score || a.sha256.localeCompare(b.sha256))[0];
    };

    for (const [i,shot] of shots.entries()) {
        const id=ids[i];
        const waiting:string[]=[];
        const references:Ref[]=[];
        const loc=locations.find(l=>str(l.image) && l.image===shot.location_image) ?? unique(locations,baseline[i]);
        const locationId=str(loc?.id)||baseline[i];
        const offscreen=names(shot.offscreen_cast_ids ?? shot.out_of_frame);
        const people=[];
        const portraitDigests=[];
        for(const name of names(shot.cast_ids)) {
            if (/^(NONE|SILENT|NARRATOR)$/i.test(name)) continue;
            const c=unique(cast,name);
            if(!c) {
                if(cast.length) waiting.push("Thiếu hồ sơ: "+name);
                people.push({id:name,name,seat:position(bp,{id:name})});
                continue;
            }
            const personId=str(c.id);
            if(offscreen.some(v=>[key(c.id),key(c.name)].includes(key(v)))) waiting.push("Nhân vật đồng thời trong và ngoài khung: "+name);
            const locked=Array.isArray(c.locks)?names(c.locks):["appearance","outfit"];
            const outfit=locked.includes("outfit") ? str(c.outfit) : "";
            const appearance=locked.includes("appearance") ? str(c.appearance) : "";
            people.push({id:personId,name:str(c.name),appearance,outfit,seat:position(bp,c)});
            const portrait=names(c.files)[0];
            const photo=portrait ? await image(root,path.join(inputs,path.basename(portrait))).catch(()=>null) : null;
            if(!photo) waiting.push("Thiếu chân dung: "+str(c.name));
            else portraitDigests.push({id:personId,sha256:photo.sha256});
        }
        for (const c of cast) {
            if (people.some(p=>p.id===c.id) || offscreen.some(v=>[key(c.id),key(c.name)].includes(key(v)))) continue;
            if (namedSubject(shot.kf_prompt,str(c.name)))
                waiting.push("Prompt có nhân vật nhưng thiếu cast_ids: "+str(c.name));
        }
        const locks={
            cast:people,offscreen,axis:str(shot.camera_axis ?? bp.camera_axis),angle:str(shot.camera_angle),
            lighting:str(loc?.lighting ?? bp.lighting),layout:str(loc?.layout ?? bp.setting),
            props:props[i],action:str(shot.action),eyeline:str(shot.eyeline),
            propDirection:str(shot.prop_continuity),
        };
        let master:Master={status:"not_required"};
        const enabled=!options.targets || options.targets.has(id);
        const priorScene=prior.find(s=>s.id===id);
        const mediaFile=str(shot.location_image);
        // A location snapshot is a candidate, never a self-certified approved frame.
        let candidate=mediaFile ? await image(root,path.join(inputs,"locations",path.basename(mediaFile))).catch(()=>null) : null;
        const required=Boolean(loc || mediaFile || bp.master_required===true || shot.master_required===true || bp.require_master_scene===true || shot.require_master_scene===true || shot.location_id || (str(bp.setting) && !shot.continuity_optional));
        const criteria=JSON.stringify({location:loc?.name??locationId,layout:locks.layout,lighting:locks.lighting,axis:locks.axis,
            exclude:"No people, text, spoilers, or late-reveal items. Clear wide establishing view; agree with layout and lighting.",
            forbiddenProps:[str(bp.reveal_prop),...rows(bp.props).filter(p=>p.first_shot||p.reveal_shot_id).map(p=>str(p.id))].filter(Boolean)});
        if(!mediaFile && required) {
            const wide=await approvedWide(i);
            if(wide) {
                master=wide;
                if(!names(shot.depends_on).includes(wide.sourceShot!))
                    references.push({id:"master:"+wide.sourceShot,path:wide.path!,sha256:wide.sha256!});
            } else {
                const identity=fingerprint([locationId,criteria]);
                candidate=generated.get(identity)??null;
                const pointer=path.join(cacheDir,"generated-"+identity+".json");
                if(!candidate) {
                    const cached=row(await json(pointer,{}));
                    const relative=str(cached.path);
                    if(cached.key===identity && /^\.runtime\/master-scenes\/[^/\\:]+\.(?:jpg|jpeg|png|webp)$/i.test(relative)) {
                        const verified=await image(root,path.join(root,relative)).catch(()=>null);
                        if(verified && verified.path===relative && verified.sha256===cached.sha256) {
                            candidate=verified;
                            generated.set(identity,verified);
                        }
                    }
                }
                if(!candidate && enabled && !waiting.length && options.create && options.review) {
                    const absolute=await options.create({locationId,criteria});
                    if(!path.isAbsolute(absolute)) throw Error("Thiếu đường dẫn Master Scene.");
                    const verified=await image(root,absolute);
                    if(!/^\.runtime\/master-scenes\/[^/]+\.(?:jpg|jpeg|png|webp)$/i.test(verified.path))
                        throw Error("Master Scene nằm ngoài thư mục cho phép.");
                    candidate=verified;
                    generated.set(identity,verified);
                    await mkdir(cacheDir,{recursive:true});
                    await saveJson(pointer,{key:identity,...verified});
                }
            }
        }
        const cacheKey=fingerprint([locationId,candidate?.sha256,criteria]);
        const cacheFile=path.join(cacheDir,cacheKey+".json");
        if (candidate) {
            let proof=row(await json(cacheFile,{}));
            if (enabled && options.review && proof.key!==cacheKey) {
                const verdict=await options.review({path:path.join(root,candidate.path),locationId,criteria});
                if (typeof verdict?.approved!=="boolean" || !str(verdict.evidence))
                    throw Error("QC Master Scene thiếu bằng chứng: "+locationId);
                const after=await image(root,path.join(root,candidate.path));
                if (after.sha256!==candidate.sha256) throw Error("Ảnh Master Scene đã đổi trong khi duyệt.");
                proof={key:cacheKey,sha256:candidate.sha256,approved:verdict.approved,evidence:str(verdict.evidence).slice(0,700)};
                await mkdir(cacheDir,{recursive:true});
                await saveJson(cacheFile,proof);
            }
            const valid=proof.key===cacheKey && proof.sha256===candidate.sha256 && proof.approved===true && !!str(proof.evidence);
            master={...candidate,status:valid?"approved":"needs_qc",evidence:str(proof.evidence)};
            if(valid && !mediaFile)
                references.push({id:"master:"+locationId,path:candidate.path,sha256:candidate.sha256});
        } else if(required && master.status!=="approved") master={status:"missing"};
        if (master.status==="missing" || master.status==="needs_qc")
            waiting.push(master.status==="missing" ? "Thiếu Master Scene: "+locationId : "Master Scene chưa đạt QC: "+locationId);
        for(const p of props[i]) {
            const ref=p.reference;
            if (!p.visible || !ref) continue;
            const cleaned=ref.path.replaceAll("\\","/");
            const checked=/^(?:01_blueprint\/(?:props|references)|inputs\/props)\/[^/]+\.(?:jpg|jpeg|png|webp)$/i.test(cleaned)
                ? await image(root,path.join(root,cleaned)).catch(()=>null) : null;
            if (!checked || ref.sha256!==checked.sha256) waiting.push("Sai tham chiếu đạo cụ: "+p.id);
            else references.push({...checked,id:ref.id});
        }
        const deps:{id:string;sha256?:unknown;inputSha256?:string}[]=[];
        for(const dep of new Set(names(shot.depends_on))) {
            const at=ids.indexOf(dep);
            if(at<0||at>=i) {waiting.push("Phụ thuộc không hợp lệ: "+dep);continue;}
            const item=qc.find(s=>s.id===dep);
            deps.push({id:dep,sha256:item?.imageSha256,inputSha256:output[at]?.inputSha256});
        }
        let layoutAnchor:Ref|undefined;
        let layoutDependency:string|undefined=deps.find(d=>d.id===shot.continuity_layout_dependency)?.id;
        // An empty set does not establish actor blocking. An already-approved shot
        // can establish it, but only when story state and the camera axis still agree.
        const seated = people.filter(p=>/^(?:back|front|near|far|seat)[_-]|^(?:left|right|center)$/i.test(str(p.seat)));
        const moving = shot.moves_seat===true || /\b(?:stands?\s+up|gets?\s+up|chang(?:e|es|ing)\s+seats?|switch(?:es|ing)?\s+seats?|sits?\s+down)\b/i.test(ascii(shot.action));
        if ((options.autoLayoutAnchors || options.planLayoutDependencies) && seated.length && locks.axis && !moving && baseline[i] && !waiting.length) {
            const space=references.length+deps.length+Number(Boolean(mediaFile));
            const canFit=space+1+people.length<=limit ||
                (limit===4 && space+1<limit && people.length>=2 && people.length<=4 &&
                    new Set(portraitDigests.map(p=>p.sha256)).size===people.length &&
                    new Set(portraitDigests.map(p=>p.id)).size===people.length);
            if(canFit) for(let n=i-1;n>=0;n--) {
                if(baseline[n]!==baseline[i] || options.targets?.has(ids[n]) ||
                    deps.some(d=>d.id===ids[n]) || references.some(r=>r.id==="master:"+ids[n])) continue;
                const previous=prior.find(s=>s.id===ids[n]);
                const current=output[n];
                if(!current) continue;
                const source=shots[n];
                if(!/^(?:ws|ews|ms|mls|wide(?: master)?|establishing|master)$/i.test(str(source.shot_size))) continue;
                const oldLock=row(current.locks);
                if(key(oldLock.axis)!==key(locks.axis) ||
                    !seated.every(p=>rows(oldLock.cast).some(x=>x.id===p.id && key(x.seat)===key(p.seat)))) continue;
                if(fingerprint(props[n].filter(p=>p.visible).map(p=>[p.id,p.after,p.holder]))!==
                    fingerprint(props[i].filter(p=>p.visible).map(p=>[p.id,p.before,p.holder]))) continue;
                const matches=qc.filter(q=>q.id===ids[n]);
                const q=matches[0];
                if(!options.autoLayoutAnchors || !previous || previous.inputSha256!==current.inputSha256 || matches.length!==1 || q.status!=="locked" || typeof q.score!=="number" || q.score<95 || q.score>100 ||
                    !Array.isArray(q.findings) || q.findings.length ||
                    !new RegExp("^(?:versions/gate1-[a-f0-9-]+/revised/)?02_keyframes/kf_"+ids[n]+"\\.jpg$","i").test(str(q.imagePath)))  {
                    if (options.planLayoutDependencies && !options.targets && !deps.length && !previous && !matches.length &&
                        master.status==="approved" && !current.waiting.length && !current.layoutDependency &&
                        candidateIsWide(source) && enabled) {
                        layoutDependency=ids[n];
                        deps.push({id:ids[n],sha256:undefined,inputSha256:current.inputSha256});
                        shot.depends_on=[ids[n]];
                        shot.continuity_layout_dependency=ids[n];
                        break;
                    }
                    continue;
                }
                const ref=await image(root,path.resolve(root,str(q.imagePath))).catch(()=>null);
                if(!ref||ref.sha256!==q.imageSha256) continue;
                layoutAnchor={...ref,id:"blocking-layout:"+ids[n]};
                references.push(layoutAnchor);
                break;
            }
        }
        const dedicated:number = references.length + deps.length + Number(Boolean(mediaFile));
        const overflow:boolean = people.length + dedicated > limit;
        const distinctDigests = new Set(portraitDigests.map(p=>p.sha256));
        const distinctIds = new Set(portraitDigests.map(p=>p.id));
        const castSheet:boolean = limit===4 && overflow && dedicated > 0 && dedicated < 4 &&
            people.length >= 2 && people.length <= 4 &&
            distinctDigests.size===people.length && distinctIds.size===people.length &&
            !waiting.length;
        if(overflow && !castSheet) waiting.push("Vượt "+limit+" ảnh tham chiếu bắt buộc; không thể gộp chân dung an toàn.");
        const inputSha256=fingerprint({id,locationId,locks,portraitDigests,castSheet,master:master.sha256,refs:references,deps,
            prompt:str(shot.kf_prompt).split("\n[Project references] ")[0]});
        const changed=Boolean(priorScene?.inputSha256 && priorScene.inputSha256!==inputSha256);
        if(changed) needsReview.push(id);
        if(enabled && waiting.length) blocked.push(id);
        if(enabled) {
            shot.continuity_lock=locks;
            shot.continuity_refs=references;
            shot.continuity_cast_sheet=castSheet;
            shot.continuity_wait=waiting;
            shot.continuity_master_sha256=mediaFile?master.sha256:undefined;
            shot.continuity_replace_location=Boolean(!mediaFile && references.some(r=>r.id.startsWith("master:")));
            shot.continuity_prompt=((layoutAnchor || layoutDependency) ? "The blocking-layout or previous-scene reference is ONLY for seating and screen direction. Keep the exact actor positions listed below; do not copy its framing, action, props or any actor outside the target cast. " : "")+"Maintain identity, outfit and layout; do not add people outside framing. Keep invisible props out of view. "+
                JSON.stringify({...locks,props:props[i].filter(p=>p.visible).map(p=>({id:p.id,before:p.before,after:p.after,holder:p.holder}))});
        }
        output.push({id,locationId,master,locks,references,layoutAnchor,layoutDependency,waiting,inputSha256,castSheet,needsReview:changed});
    }
    const result={schemaVersion:1,scenes:output,needsReview,blocked};
    await saveJson(path.join(imageRun,"01_blueprint","continuity.json"),result);
    await saveJson(file,bp);
    return result;
}

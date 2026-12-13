import {randomUUID} from "node:crypto";
import {existsSync} from "node:fs";
import {mkdir,writeFile,readFile} from "node:fs/promises";
import path from "node:path";
import {z} from "zod";
import {saveJson} from "./swarm-snapshot.js";
import type {FsStorage} from "../storage/fs-storage.js";
import {getSwarmProjectDetail,listSwarmProjects,startSwarmRun} from "./swarm-workflow.js";

const setSchema=z.object({id:z.string().uuid(),name:z.string().min(1).max(100),lighting:z.string().max(300),
    layout:z.string().max(600),props:z.string().max(600),from:z.number().int().positive(),until:z.number().int().positive(),
    scene:z.string().max(80),image:z.string().optional()});
const change=z.object({from:z.number().int().positive(),field:z.string().trim().min(1).max(120),value:z.string().trim().max(1000),
    approved:z.boolean(),source:z.string().max(180),agentId:z.string().optional()});
const plan=z.object({id:z.string(),brief:z.string(),seconds:z.number(),count:z.number(),scenes:z.number(),
    episodes:z.array(z.object({commandId:z.string(),number:z.number()}))});
const book=z.object({locations:z.array(setSchema).default([]),revision:z.number(),series:z.string(),changes:z.array(change),plans:z.array(plan),commands:z.array(z.string())});
export const planInput=z.object({
    projectId:z.string().min(1),brief:z.string().trim().min(1).max(3000),
    count:z.number().int().min(1).max(100),seconds:z.number().int().min(1).max(120),
    commandId:z.string().uuid(),revision:z.number().int().nonnegative(),
});
const modify=planInput.pick({projectId:true,commandId:true,revision:true});
const commandSchema=z.discriminatedUnion("action",[
    planInput.extend({action:z.literal("plan")}),
    modify.extend({action:z.literal("location"),location:setSchema}),
    modify.extend({action:z.literal("memory"),entry:change}),
    modify.extend({action:z.literal("series"),series:z.string().trim().max(120)}),
    modify.extend({action:z.literal("inherit"),sourceId:z.string(),episode:z.number().int().positive(),from:z.number().int().positive()}),
    modify.extend({action:z.literal("sample"),planId:z.string()}),
    modify.extend({action:z.literal("release"),planId:z.string()}),
]);
type Book=z.infer<typeof book>;
const locks=new Set<string>();
export async function storeReferenceLocation(project:string,id:string,location:z.infer<typeof setSchema>){
    if(locks.has(id))throw Error("Dự án đang cập nhật. Hãy tiếp tục khi lưu xong.");
    locks.add(id);
    try{
        const book=await readBook(project);
        const index=book.locations.findIndex(l=>l.id===location.id);
        if(index<0)book.locations.push(setSchema.parse(location));
        else book.locations[index]=setSchema.parse({...book.locations[index],image:location.image});
        book.revision++;
        await saveJson(path.join(project,"production.json"),book);
    }finally{locks.delete(id);}
}
export async function readBook(dir:string):Promise<Book>{
    const file=path.join(dir,"production.json");
    return existsSync(file)?book.parse(JSON.parse(await readFile(file,"utf8"))):{locations:[],revision:0,series:"",changes:[],plans:[],commands:[]};
}
export function continuity(data:Book,episode:number,agentId?:string) {
    const current=new Map<string,string>();
    for(const entry of data.changes.filter(c=>c.approved && c.from<=episode && c.agentId===agentId).sort((a,b)=>a.from-b.from)){
        if(entry.value)current.set(entry.field,entry.value);else current.delete(entry.field);
    }
    return Object.fromEntries(current);
}
export async function production(storage:FsStorage,projectId:string,raw?:unknown){
    const input=raw===undefined?undefined:commandSchema.parse(raw);
    if(input && (input.projectId!==projectId||locks.has(projectId)))throw new Error("PROJECT_BUSY");
    if(input)locks.add(projectId);
    try{
        const project=await getSwarmProjectDetail(storage,projectId);
        const data=await readBook(project.projectDir);
        const byCommand=new Map(project.runs.map(r=>[r.commandId,r]));
        if(input && !data.commands.includes(input.commandId)){
            if(input.revision!==data.revision)throw new Error("STALE_REVISION");
            if(input.action==="plan"){
                data.plans.unshift({id:input.commandId,count:input.count,seconds:input.seconds,brief:input.brief,
                    scenes:Math.ceil(input.seconds/10),episodes:Array.from({length:input.count},(_,i)=>({number:i+1,commandId:randomUUID()}))});
            }else if(input.action==="location"){
                const loc=input.location;
                if(loc.from>loc.until)throw new Error("Khoảng tập không hợp lệ");
                if(loc.image){
                    const m=/^data:image\/(jpeg|png|webp);base64,(.+)$/.exec(loc.image);
                    if(!m)throw new Error("Chỉ nhận ảnh JPG, PNG, WebP");
                    const dir=path.join(project.projectDir,"project_data","locations");
                    await mkdir(dir,{recursive:true});
                    const file=input.commandId+"."+m[1];
                    await writeFile(path.join(dir,file),Buffer.from(m[2],"base64"));
                    loc.image=file;
                }
                data.locations.push(loc);
            }else if(input.action==="memory"){
                const agent=input.entry.agentId;
                if(agent && !project.workflow.agents.some(a=>a.id===agent))throw new Error("UNKNOWN_AGENT");
                if(input.entry.approved) data.changes=data.changes.filter(c=>c.approved || c.field!==input.entry.field || c.from!==input.entry.from || c.agentId!==agent);
                data.changes.push(input.entry);
            }else if(input.action==="inherit"){
                if(!data.series||projectId===input.sourceId)throw new Error("SERIES_MISMATCH");
                const source=await getSwarmProjectDetail(storage,input.sourceId);
                const previous=await readBook(source.projectDir);
                if(previous.series!==data.series)throw new Error("SERIES_MISMATCH");
                if(previous.changes.some(c=>!c.agentId&&!c.approved&&c.from<=input.episode))throw new Error("Tập nguồn còn ghi chú chưa duyệt");
                for(const [field,value] of Object.entries(continuity(previous,input.episode))) {
                    data.changes.push({field,value,from:input.from,source:input.sourceId+" / T"+input.episode+" / r"+previous.revision,approved:false});
                }
            }else if(input.action==="series"){
                data.series=input.series;
            }else{
                const item=data.plans.find(p=>p.id===input.planId);
                if(!item)throw new Error("PLAN_NOT_FOUND");
                const pilot=byCommand.get(item.episodes[0].commandId);
                if(input.action==="release" && (pilot?.status!=="completed" || !pilot.steps.every(s=>s.status==="completed") ||
                    pilot.steps.some(s=>s.type==="gate" && s.gateDecision?.decision!=="approve")))throw new Error("SAMPLE_NOT_APPROVED");
                const work=(input.action==="sample"?item.episodes.slice(0,1):item.episodes.slice(1)).filter(ep=>!byCommand.has(ep.commandId));
                if(work.some(ep=>data.changes.some(c=>!c.approved && c.from<=ep.number && !c.agentId)))
                    throw new Error("Cần duyệt các ghi nhớ tạm tính trước khi chạy");
                for(const ep of work){
                    if(byCommand.has(ep.commandId))continue;
                    const episode=ep.number;

                    const locations=data.locations.filter(l=>l.from<=episode&&episode<=l.until);
                    const notes=Object.fromEntries(project.workflow.agents.map(a=>[a.id,continuity(data,episode,a.id)]));
                    const run=await startSwarmRun(storage,projectId,{commandId:ep.commandId,mode:episode===1?"gated":project.mode,
                        title:(data.series||project.name).slice(0,110)+" · Tập "+episode,
                        episodeNumber:episode,sceneCount:item.scenes,episodeNotes:notes,locationFiles:locations.flatMap(l=>l.image?[l.image]:[]),
                        brief:[item.brief,"Tập "+episode+"/"+item.count+", mục tiêu "+item.seconds+" giây.",
                               "Bối cảnh theo cảnh. Dùng location_image trùng tên image trong shot tương ứng. "+JSON.stringify(locations),
                               "Liên tục đã duyệt: "+JSON.stringify(continuity(data,episode))].join("\n")});
                    byCommand.set(ep.commandId,run);
                }
            }
            data.revision++;
            data.commands.push(input.commandId);
            await saveJson(path.join(project.projectDir,"production.json"),data);
        }
        const linked:Array<{id:string;name:string}>=[];
        if(data.series){
            for(const candidate of (await listSwarmProjects(storage)).projects){
                if(candidate.id===projectId)continue;
                const peer=await readBook(candidate.projectDir).catch(()=>null);
                if(peer?.series===data.series)linked.push({id:candidate.id,name:candidate.name});
            }
        }
        return {...data,linked,commands:undefined,plans:data.plans.map(p=>({...p,episodes:p.episodes.map(e=>{
            const r=byCommand.get(e.commandId);
            return {number:e.number,runId:r?.runId,status:r?.status??"draft"};
        })}))};
    }finally{if(input)locks.delete(projectId);}
}

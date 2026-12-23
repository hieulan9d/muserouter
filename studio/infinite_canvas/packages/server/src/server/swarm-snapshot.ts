import {createHash, randomUUID} from "node:crypto";
import {existsSync} from "node:fs";
import {cp, lstat, mkdir, readFile, readdir, rename, writeFile} from "node:fs/promises";
import path from "node:path";
import type {SwarmWorkflow} from "./swarm-store.js";

export async function saveJson(file:string, value:unknown) {
    const pending = file + "." + randomUUID() + ".tmp";
    await writeFile(pending, JSON.stringify(value,null,2), {flush:true});
    // A Windows reader can briefly hold the target without FILE_SHARE_DELETE.
    for(let attempt=0;;attempt++){
        try {await rename(pending,file);return;}
        catch(error){
            if(attempt>=6 || !["EPERM","EACCES","EBUSY"].includes((error as NodeJS.ErrnoException).code??"")) throw error;
            await new Promise(resolve=>setTimeout(resolve,15*2**attempt));
        }
    }
}

async function copyTree(source:string, target:string) {
    const root = path.resolve(source);
    if (path.resolve(target).startsWith(root + path.sep)) throw new Error("Không thể lưu dự án bên trong gói.");
    await cp(source,target,{recursive:true,filter:async file=>{
        if (/^(?:__pycache__|\.git|\.env.*|node_modules|\.venv|muse-api.*\.json|.*\.pyc)$/i.test(path.basename(file))) return false;
        if ((await lstat(file)).isSymbolicLink()) throw new Error("Không sao chép liên kết trong gói.");
        return true;
    }});
}

async function seal(dir:string,wf:SwarmWorkflow) {
    const files:Record<string,string>={};
    for (const rel of (await readdir(dir,{recursive:true,withFileTypes:true})).filter(f=>f.isFile())
        .map(f=>path.relative(dir,path.join(f.parentPath,f.name))).sort()) {
        files[rel]=createHash("sha256").update(await readFile(path.join(dir,rel))).digest("hex");
    }
    const digest=createHash("sha256").update(JSON.stringify(files)).digest("hex");
    await saveJson(path.join(dir,"snapshot.json"),{pack:wf.id,version:wf.version,digest,files});
}

// The project owns the executable copy. A run freezes inputs and role prompts as well.
async function freezeProject(project:string,source:string,wf:SwarmWorkflow,library:string) {
    const dest=path.join(project,".pack");
    if (existsSync(dest)) return dest;
    const temp=dest+"-"+randomUUID();
    await copyTree(source,temp);
    if (wf.id==="nam-drama-muse-v52") {
        for (const kind of ["sfx","bgm"]) {
            const dir=path.join(library,kind);
            if (!existsSync(dir)) continue;
            const out=path.join(temp,"03_Tai_Nguyen_Mau",kind);
            await mkdir(out,{recursive:true});
            for (const name of await readdir(dir)) if (/\.mp3$/i.test(name))
                await cp(path.join(dir,name),path.join(out,name),{force:false});
        }
    }
    await saveJson(path.join(temp,"workflow.json"),wf);
    await seal(temp,wf);
    await rename(temp,dest);
    return dest;
}

const pendingPacks=new Map<string,Promise<string>>();
export async function freezePack(...args:Parameters<typeof freezeProject>){
    const project=args[0];
    const existing=pendingPacks.get(project);
    if(existing)return existing;
    const work=freezeProject(...args);
    pendingPacks.set(project,work);
    try{return await work;}finally{pendingPacks.delete(project);}
}

export async function freezeRun(project:string,run:string,wf:SwarmWorkflow,source:string,library:string,context:string,
    beforeSeal?:(snapshot:string)=>Promise<void>) {
    const dest=path.join(run,".snapshot");
    if (existsSync(dest)) return dest;
    const temp=dest+"-"+randomUUID();
    await mkdir(temp,{recursive:true});
    if (wf.steps.some(s=>s.scriptPath)) {
        const pack=await freezePack(project,source,wf,library);
        await copyTree(pack,path.join(temp,"pack"));
        for (const step of wf.steps) {
            if(!step.scriptPath)continue;
            const local=path.join(project,step.scriptPath);
            if(existsSync(local))await copyTree(local,path.join(temp,"pack",step.scriptPath));
        }
    }
    for (const agent of wf.agents) {
        const dir=path.join(project,agent.folder);
        if (existsSync(dir)) await copyTree(dir,path.join(temp,"roles",agent.folder));
    }
    if (existsSync(path.join(project,"inputs"))) await copyTree(path.join(project,"inputs"),path.join(temp,"inputs"));
    await saveJson(path.join(temp,"workflow.json"),wf);
    if(existsSync(path.join(run,".locations")))await copyTree(path.join(run,".locations"),path.join(temp,"inputs","locations"));
    const chars=path.join(project,"project_data","characters","characters.json");
    if(existsSync(chars)){
        const castDir=path.join(temp,"inputs");
        await mkdir(castDir,{recursive:true});
        const cast=[];
        for(const c of JSON.parse(await readFile(chars,"utf8"))){
            const files:string[]=[];
            for(const rel of [c.imagePath,c.views?.angle,c.views?.body]){
                if(!rel || !/\.(jpe?g|webp|png)$/i.test(rel))continue;
                const file=path.basename(rel);
                const src=path.join(path.dirname(chars),file);
                if(!existsSync(src))continue;
                await copyTree(src,path.join(castDir,file));
                files.push(file);
            }
            cast.push({id:c.id,name:c.name,files,locks:c.locks,appearance:c.appearance,outfit:c.outfit,voice:c.voice,notes:c.notes,imageExpected:Boolean(c.imagePath)});
        }
        await saveJson(path.join(castDir,"cast.json"),cast);
    }
    await saveJson(path.join(temp,"context.json"),{context});
    await beforeSeal?.(temp);
    await seal(temp,wf);
    await rename(temp,dest);
    return dest;
}

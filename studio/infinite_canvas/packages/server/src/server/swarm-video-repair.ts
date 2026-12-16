import {createHash,randomUUID} from "node:crypto";
import {createReadStream, existsSync} from "node:fs";
import {copyFile, cp, mkdir, readFile, readdir, rename} from "node:fs/promises";
import path from "node:path";

export function videoRepairDir(run: string, stage: string) {
    if (!/^gate2-[a-f0-9-]+$/i.test(stage)) throw Error("Invalid Gate 2 candidate");
    return path.join(run, "versions", stage, "revised");
}

export async function stageVideoRepair(run:string, baseline:string, targets:string[], ids:string[], confirmed?:ReadonlySet<string>) {
    const active = new Set(targets);
    if (targets.some(id => !ids.includes(id)) ||
        ids.some(id => !/^[A-Za-z0-9_-]+$/.test(id))) throw Error("Gate 2 did not select valid clips");
    const stage = "gate2-" + randomUUID();
    const next = videoRepairDir(run, stage);
    const clips = path.join(baseline,"03_production","clips_raw");
    const out = path.join(next,"03_production","clips_raw");
    await mkdir(out,{recursive:true});
    for (const id of ids) {
        const source = path.join(clips,id+"_muse_raw.mp4");
        if (!existsSync(source) && (!active.has(id) || !confirmed?.has(id))) throw Error("Gate 2 missing original clip " + id);
        if (active.has(id)) {
            const sidecar = source+".scene.json";
            if (existsSync(sidecar)) {
                const state = JSON.parse(await readFile(sidecar,"utf8"));
                if (!["artifact_ready","remote_failed"].includes(state.status) && !confirmed?.has(id)) throw Error("Unresolved remote clip " + id);
            }
            continue;
        }
        for (const tail of ["",".scene.json",".whisper.json"]) {
            if (existsSync(source+tail)) await copyFile(source+tail,path.join(out,path.basename(source)+tail));
        }
    }
    if (!active.size) await copyFile(path.join(baseline,"03_production","forensic_whisper.json"),
        path.join(next,"03_production","forensic_whisper.json"));
    const blueprint = path.join(next,"01_blueprint");
    await mkdir(blueprint,{recursive:true});
    await copyFile(path.join(run,"01_blueprint","episode_blueprint.json"),path.join(blueprint,"episode_blueprint.json"));
    await cp(path.join(run,"02_keyframes"),path.join(next,"02_keyframes"),{recursive:true});
    return stage;
}

async function digest(file:string) {
    const hash=createHash("sha256");
    for await(const chunk of createReadStream(file)) hash.update(chunk);
    return hash.digest("hex");
}

export async function publishVideoRepair(run:string, stage:string, reviewedHash?:string) {
    const candidate = videoRepairDir(run,stage);
    const verified = path.join(candidate,"03_production");
    const final = (await readdir(verified)).find(name=>/_final\.mp4$/i.test(name));
    if (!final) throw Error("Missing Gate 2 final video");
    const reviewed = reviewedHash ?? await digest(path.join(verified,final));
    if (await digest(path.join(verified,final)) !== reviewed) throw Error("Gate 2 final video changed after review");

    const parent = path.dirname(candidate);
    const promotion = path.join(parent,"promotion-ready");
    const original = path.join(parent,"original-production");
    const live = path.join(run,"03_production");
    // Fixed paths make both rename crash windows observable on restart. Only
    // a complete copy can become promotion-ready; an abandoned copy stays separate.
    if (!existsSync(promotion) && !existsSync(original)) {
        const temp = path.join(parent,"promotion-copy-"+randomUUID());
        await cp(verified,temp,{recursive:true});
        await rename(temp,promotion);
    }
    if (existsSync(promotion) && await digest(path.join(promotion,final)) !== reviewed) throw Error("Gate 2 prepared final is stale");
    if (existsSync(live) && !existsSync(original)) await rename(live,original);
    if (!existsSync(live) && existsSync(original)) {
        if (!existsSync(promotion)) {
            await rename(original,live);
            throw Error("Gate 2 promotion missing; restored original production");
        }
        try { await rename(promotion,live); }
        catch(error) {
            await rename(original,live);
            throw error;
        }
    }
    if (!existsSync(original) || await digest(path.join(live,final)) !== reviewed) {
        throw Error("Gate 2 promotion does not match the reviewed version");
    }
    return "03_production/" + final;
}

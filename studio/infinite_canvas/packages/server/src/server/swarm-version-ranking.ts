import {createHash} from "node:crypto";

export const mandatoryLocks=["identity","wardrobe","placement","environment","props","action"] as const;
type LockName=(typeof mandatoryLocks)[number];
export type LockProof={lock:LockName;status:"pass"|"fail"|"not_applicable";evidence:string};
export type ChainEvidence={score:number;verdict:"PASS"|"FAIL";hard_fails:unknown[];machineFail?:boolean;
    scenes?:{id:string;score:number;findings:{severity:string}[];checks?:LockProof[]}[]};

export function provenLocks(checks:LockProof[]|undefined):boolean {
    if (!checks || checks.length!==mandatoryLocks.length) return false;
    return mandatoryLocks.every(lock=>{
        const matched=checks.filter(c=>c.lock===lock);
        return matched.length===1 && ["pass","not_applicable"].includes(matched[0].status) &&
            Boolean(matched[0].evidence?.trim());
    });
}

function stable(data:unknown):unknown {
    if(Array.isArray(data)) return data.map(stable);
    if(data && typeof data==="object") return Object.fromEntries(Object.entries(data).sort(([a],[b])=>a.localeCompare(b))
        .map(([key,value])=>[key,stable(value)]));
    return data;
}

export function provenanceDigest(data:unknown):string {
    return createHash("sha256").update(JSON.stringify(stable(data))).digest("hex");
}

const presentation=new Set(["kf_prompt","imagePrompt","vprompt","videoPrompt","continuity_prompt","continuity_wait","continuity_refs","ref_paths"]);
export function storyInputs(blueprint:unknown):unknown {
    if(Array.isArray(blueprint)) return blueprint.map(storyInputs);
    if(blueprint && typeof blueprint==="object") return Object.fromEntries(Object.entries(blueprint)
        .filter(([key])=>!presentation.has(key)).map(([key,value])=>[key,storyInputs(value)]));
    return blueprint;
}

export type RankedChain={input:string;version:string;media:Record<string,string>;proof:ChainEvidence};
export function eligibleChain(chain:RankedChain, ids:string[]):boolean {
    const rows=chain.proof.scenes??[];
    return Boolean(chain.input && chain.version && chain.proof.verdict==="PASS" && !chain.proof.machineFail &&
        Number.isFinite(chain.proof.score) && chain.proof.score>=95 && chain.proof.score<=100 &&
        !chain.proof.hard_fails.length && rows.length===ids.length &&
        Object.keys(chain.media).length>0 && Object.values(chain.media).every(d=>/^[a-f0-9]{64}$/.test(d)) &&
        ids.every(id=>{
            const found=rows.filter(row=>row.id===id);
            return found.length===1 && Number.isFinite(found[0].score) && found[0].score>=0 && found[0].score<=100 &&
                !found[0].findings.some(f=>f.severity==="blocking") && provenLocks(found[0].checks);
        }));
}

export function bestCompatibleChain(candidate:RankedChain,incumbent:RankedChain|undefined,ids:string[]) {
    if(!eligibleChain(candidate,ids)) return "ineligible" as const;
    if(!incumbent || incumbent.input!==candidate.input || !eligibleChain(incumbent,ids)) return "candidate" as const;
    const rank=(x:RankedChain)=>[x.proof.score,Math.min(...x.proof.scenes!.map(s=>s.score)),
        x.proof.scenes!.reduce((sum,s)=>sum+s.score,0)];
    const a=rank(candidate),b=rank(incumbent);
    for(let i=0;i<a.length;i++) if(a[i]!==b[i]) return a[i]>b[i]?"candidate" as const:"incumbent" as const;
    return "incumbent" as const;
}

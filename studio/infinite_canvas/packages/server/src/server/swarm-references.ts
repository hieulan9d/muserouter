import {existsSync} from "node:fs";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {saveJson} from "./swarm-snapshot.js";

type Profile={id:string,name:string,files:string[],locks?:string[],appearance?:string,outfit?:string,voice?:string,notes?:string,imageExpected?:boolean};
type Location={id:string,name:string,image?:string,layout:string,lighting:string,props:string,scene:string};
const norm=(s:unknown)=>String(s??"").trim().normalize("NFC").toLowerCase();
const list=(v:unknown)=>Array.isArray(v)?v.map(norm):typeof v==="string"?v.split(",").map(norm):[];
export async function bindReferences(run:string,snapshot:string,locationRoot=run){
    const dir=path.join(snapshot,"inputs");
    const bpFile=path.join(run,"01_blueprint","episode_blueprint.json");
    const castFile=path.join(dir,"cast.json");
    const locFile=path.join(locationRoot,"locations.json");
    const cast:Profile[]=existsSync(castFile)?JSON.parse(await readFile(castFile,"utf8")):[];
    const locations:Location[]=existsSync(locFile)?JSON.parse(await readFile(locFile,"utf8")):[];
    if(!cast.length&&!locations.length)return 0;
    const bp=JSON.parse(await readFile(bpFile,"utf8"));
    const audit=[];
    for(const shot of bp.shots){
        const empty=Array.isArray(shot.cast_ids)&&shot.cast_ids.length===0;
        const ids=list(shot.cast_ids);
        const match=(v:string)=>cast.filter(c=>[norm(c.id),norm(c.name)].includes(v));
        const chosen=new Set<Profile>();
        if(!empty && cast.length){
            for(const id of ids){
                const found=match(id);
                if(found.length===1)chosen.add(found[0]);
                else if(ids.length>1||match(norm(shot.speaker)).length!==1)
                    throw Error("Cảnh "+shot.id+" chưa khớp nhân vật "+id+". Kiểm tra cast_ids.");
            }
            if(!chosen.size){
                const speakers=match(norm(shot.speaker));
                if(speakers.length===1)chosen.add(speakers[0]);
                else if(cast.length===1)chosen.add(cast[0]);
                else throw Error("Cảnh "+shot.id+" thiếu cast_ids rõ ràng.");
            }
        }
        const people=cast.filter(c=>chosen.has(c));
        const applicable=locations.filter(l=>!l.scene||norm(l.scene)===norm(shot.id)||norm(l.scene)===norm(shot.scene));
        const key=norm(shot.location_image||shot.location_id||shot.location);
        const exact=applicable.filter(l=>key&&[l.image,l.id,l.name].map(norm).includes(key));
        const specific=applicable.filter(l=>l.scene);
        const options=exact.length?exact:specific.length?specific:applicable;
        if(options.length>1||(!options.length&&shot.location_image&&locations.length))
            throw Error("Cảnh "+shot.id+" chưa xác định được bối cảnh. Kiểm tra location_image.");
        const loc=options[0];
        if(loc?.image&&!existsSync(path.join(dir,"locations",path.basename(loc.image))))throw Error("Thiếu ảnh "+loc.name);
        if(locations.length)shot.location_image=loc?.image??"";
        const limit=loc?.image?3:4;
        if(people.filter(c=>c.files.length).length>limit)throw Error("Cảnh "+shot.id+" vượt giới hạn 4 ảnh tham chiếu.");
        const files:string[]=[];
        for(let angle=0;angle<3;angle++)for(const c of people){
            if(c.imageExpected&&!c.files.length)throw Error("Thiếu chân dung "+c.name);
            if(c.files[angle]&&files.length<limit)files.push(c.files[angle]);
        }
        if(cast.length){
            shot.cast_ids=people.map(c=>c.id);
            if(!files.length&&people.length)shot.ref_paths=[];
        }
        const details=people.map(c=>{
            const locks=c.locks??["appearance","outfit","voice"];
            return [c.name,locks.includes("appearance")&&c.appearance,locks.includes("outfit")&&c.outfit,
                locks.includes("voice")&&c.voice,c.notes].filter(Boolean).join(", ");
        });
        if(loc)details.push("Environment: "+[loc.name,loc.layout,loc.lighting,loc.props].filter(Boolean).join(", "));
        const marker="\n[Project references] ";
        for(const field of ["kf_prompt","vprompt"]){
            if(shot[field])shot[field]=String(shot[field]).split(marker)[0]+(details.length?marker+details.join(" | "):"");
        }
        audit.push({shot:shot.id,cast:shot.cast_ids,files,location:loc?.name,background:loc?.image,details});
    }
    await saveJson(bpFile,bp);
    await saveJson(path.join(run,"01_blueprint","references.json"),audit);
    return audit.length;
}

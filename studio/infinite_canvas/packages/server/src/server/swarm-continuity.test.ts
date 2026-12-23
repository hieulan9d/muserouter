import {test} from "node:test";
import assert from "node:assert/strict";
import {mkdtemp,mkdir,writeFile,readFile,rm} from "node:fs/promises";
import {createHash} from "node:crypto";
import {tmpdir} from "node:os";
import path from "node:path";
import {bindSceneContinuity} from "./swarm-continuity.js";

const sha=(text:string)=>createHash("sha256").update(text).digest("hex");
async function fixture(t:{after:(fn:()=>Promise<void>)=>void}) {
    const root=await mkdtemp(path.join(tmpdir(),"studio-scenes-"));
    t.after(async()=>{await rm(root,{force:true,recursive:true});});
    const media=path.join(root,".snapshot");
    const file=path.join(root,"01_blueprint","episode_blueprint.json");
    const save=async (file:string,value:unknown)=>{
        await mkdir(path.dirname(file),{recursive:true});
        await writeFile(file,typeof value==="string"?value:JSON.stringify(value));
    };
    const input=(file:string,value:unknown)=>save(path.join(media,"inputs",file),value);
    const loc=(name:string)=>input("locations/"+name+".jpg",name);
    await loc("hall");await loc("street");
    await input("actor.jpg","portrait");
    await input("cast.json",[{id:"a",name:"Mai",appearance:"braids",outfit:"red coat",files:["actor.jpg"]}]);
    await save(path.join(root,"locations.json"),["hall","street"].map(id=>({id,image:id+".jpg",lighting:"warm",layout:id})));
    const blueprint={setting:"home",seat_lock:{Mai:"left"},camera_axis:"north",reveal_prop:"case",reveal_shot_id:"B",
        shots:[{id:"A",cast_ids:["a"],location_image:"hall.jpg",shot_size:"WS"},
            {id:"B",cast_ids:["a"],location_image:"hall.jpg",prop_continuity:[{id:"case",before:"closed",after:"open",holder:"a"}]},
            {id:"C",cast_ids:[],offscreen_cast_ids:["a"],location_image:"street.jpg",shot_size:"CU"}]};
    await save(file,blueprint);
    const load=async()=>JSON.parse(await readFile(file,"utf8"));
    const bind=(opts:Parameters<typeof bindSceneContinuity>[4]={})=>bindSceneContinuity(root,media,root,root,opts);
    return {root,file,load,save,input,bind,blueprint};
}
test("one review per master and project; change only dependent inputs, no timing or cast drift",async t=>{
    const f=await fixture(t);
    const calls:string[]=[];
    const review=async ({locationId}:{locationId:string})=>{calls.push(locationId);return {approved:true,evidence:"Empty, appropriate light and geometry"};};
    const one=await f.bind({review});
    assert.deepEqual(calls,["hall","street"]);
    assert.deepEqual(one.blocked,[]);
    const [a,b,c]=(await f.load()).shots;
    assert.equal(a.continuity_master_sha256,sha("hall"));
    assert.deepEqual(a.continuity_lock.cast,[{id:"a",name:"Mai",appearance:"braids",outfit:"red coat",seat:"left"}]);
    assert.equal(a.continuity_lock.axis,"north");
    assert.equal(a.continuity_lock.lighting,"warm");
    assert.equal(a.continuity_prompt.includes("case"),false);
    assert.deepEqual(b.continuity_lock.props,[{id:"case",before:"closed",after:"open",holder:"a",visible:true}]);
    assert.equal(c.continuity_lock.props[0].visible,false);
    assert.equal(c.continuity_lock.props[0].after,"open");
    assert.deepEqual(c.continuity_lock.offscreen,["a"]);
    assert.equal(c.continuity_prompt.includes("case"),false);
    assert.deepEqual((await f.bind({review})).needsReview,[]);
    assert.equal(calls.length,2);
    await f.input("locations/hall.jpg","hall 2");
    assert.deepEqual((await f.bind({review})).needsReview,["A","B"]);
    assert.equal(calls.length,3);
    await f.input("actor.jpg","different portrait");
    assert.deepEqual((await f.bind({review})).needsReview,["A","B"]);
    const g=await fixture(t);
    assert.deepEqual((await g.bind()).blocked,["A","B","C"]);
});
test("no inferred approval from missing, stale, failed or malformed evidence",async t=>{
    const f=await fixture(t);
    const result=await f.bind({review:async ({locationId})=>({approved:locationId==="street",evidence:"mock evidence"})});
    assert.deepEqual(result.blocked,["A","B"]);
    assert.equal(result.scenes[0].master.status,"needs_qc");
    assert.equal(result.scenes[2].master.status,"approved");
    await f.input("locations/hall.jpg","changed");
    await assert.rejects(f.bind({review:async()=>({approved:true,evidence:""})}),/bằng chứng/);
    await assert.rejects(f.bind({review:async()=>{await f.input("locations/hall.jpg","changed again");return {approved:true,evidence:"before update"};}}),/đã đổi/);
    const bp=await f.load();bp.shots[0].location_image="missing.jpg";
    await f.save(f.file,bp);
    const held=await f.bind({targets:new Set(["A"])});
    assert.deepEqual(held.blocked,["A"]);
    assert.equal(held.scenes[0].master.status,"missing");
});
test("only prior locked and hash-matched wide shot can be used as a master",async t=>{
    const f=await fixture(t);
    const bp=await f.load();
    bp.shots.forEach((s:{location_image?:string})=>{delete s.location_image;});
    await f.save(f.file,bp);
    const rel="02_keyframes/kf_A.jpg";
    await f.save(path.join(f.root,rel),"wide");
    const qc=path.join(f.root,"04_qc_reports/scene_qc.json");
    const approved={id:"A",status:"locked",score:97,findings:[],imagePath:rel,imageSha256:sha("wide")};
    await f.save(qc,{scenes:[approved]});
    const targets=new Set(["B"]);
    const reviewed=await f.bind({targets});
    assert.equal(reviewed.scenes[1].master.sourceShot,"A");
    assert.deepEqual((await f.load()).shots[1].continuity_refs,[{id:"master:A",path:rel,sha256:sha("wide")}]);
    await f.save(qc,{scenes:[{...approved,findings:[{severity:"blocking"}]}]});
    assert.deepEqual((await f.bind({targets})).blocked,["B"]);
    await f.save(qc,{scenes:[approved]});
    await f.save(path.join(f.root,rel),"changed");
    assert.deepEqual((await f.bind({targets})).blocked,["B"]);
});
test("unapproved early prop, contradictory transition or bad dependency cannot leak into rendering",async t=>{
    const f=await fixture(t);
    const bp=await f.load();
    bp.shots[0].prop_continuity=[{id:"case",visible:true}];
    await f.save(f.file,bp);await assert.rejects(f.bind(),/chưa được phép/);
    delete bp.shots[0].prop_continuity;
    bp.shots[2].prop_continuity=[{id:"case",before:"closed"}];
    await f.save(f.file,bp);await assert.rejects(f.bind(),/trạng thái/);
    delete bp.shots[2].prop_continuity;
    bp.shots[0].depends_on=["C"];
    await f.save(f.file,bp);
    const out=await f.bind({review:async()=>({approved:true,evidence:"ok"})});
    assert.deepEqual(out.blocked,["A"]);
});

test("explicitly described cast cannot disappear from attachments, offscreen and comparison mentions are not inferred",async t=>{
    const f=await fixture(t);
    const bp=await f.load();
    bp.shots[0].cast_ids=[];
    bp.shots[0].kf_prompt="Wide shot. Mai, 24, long hair, standing on the left.";
    bp.shots[1].cast_ids=[];
    bp.shots[1].kf_prompt="A close-up looking across toward Mai. No Mai visible.";
    bp.shots[2].kf_prompt="No Mai. @director Mai, 24, from previous QC";
    await f.save(f.file,bp);
    const result=await f.bind({review:async()=>({approved:true,evidence:"ok"})});
    assert.deepEqual(result.blocked,["A"]);
    assert.match(result.scenes[0].waiting.join(" "),/cast_ids/);
});

test("missing Master generation is explicit, shared, independently reviewed and not part of timeline",async t=>{
    const f=await fixture(t);
    const bp=await f.load();
    bp.shots.forEach((s:Record<string,unknown>)=>{delete s.location_image;});
    await f.save(f.file,bp);
    const local=path.join(f.root,".runtime/master-scenes/master.png");
    let creates=0, reviews=0;
    const create=async()=>{ creates++;await f.save(local,"generated");return local; };
    const review=async()=>{ reviews++;return {approved:true,evidence:"no people or reveals"}; };
    assert.deepEqual((await f.bind({create})).blocked,["A","B","C"]);
    assert.equal(creates,0);
    const result=await f.bind({create,review});
    assert.equal(creates,1);assert.equal(reviews,1);
    assert.deepEqual(result.blocked,[]);
    const next=await f.load();
    assert.equal(next.shots.length,3);
    assert.equal(next.shots[0].continuity_refs[0].sha256,sha("generated"));
    assert.equal(next.shots[0].continuity_refs[0].path,".runtime/master-scenes/master.png");
    const reloaded=await f.bind({create,review});
    assert.equal(creates,1);assert.equal(reviews,1);
    assert.deepEqual(reloaded.needsReview,[]);
    next.setting="different set";
    await f.save(f.file,next);
    await assert.rejects(f.bind({create:async()=>path.join(f.root,".snapshot/inputs/actor.jpg"),review}),/ngoài thư mục/);
});

test("four unique cast plus Master and visible prop can share a cast sheet; ambiguous portraits cannot",async t=>{
    const f=await fixture(t);
    const bp=await f.load();
    const profiles=[];
    for (const id of ["a","b","c","d"]) {
        await f.input(id+".jpg",id);
        profiles.push({id,name:id,files:[id+".jpg"]});
    }
    await f.input("cast.json",profiles);
    bp.shots[1].cast_ids=["a","b","c","d"];
    await f.save(path.join(f.root,"01_blueprint/props/case.jpg"),"prop");
    bp.shots[1].prop_continuity[0].reference={path:"01_blueprint/props/case.jpg",sha256:sha("prop")};
    await f.save(f.file,bp);
    const review=async()=>({approved:true,evidence:"clear"});
    assert.deepEqual((await f.bind({review})).blocked,[]);
    const out=await f.load();
    assert.equal(out.shots[0].continuity_cast_sheet,false);
    assert.equal(out.shots[1].continuity_cast_sheet,true);
    assert.equal(out.shots[1].continuity_refs[0].id,"prop:case");
    assert.equal(out.shots[1].continuity_master_sha256,sha("hall"));
    assert.equal(out.shots[2].continuity_refs.length,0);
    await f.input("d.jpg","a");
    assert.deepEqual((await f.bind({review})).blocked,["B"]);
    assert.equal((await f.load()).shots[1].continuity_cast_sheet,false);
});

test("opt-in seat anchor matches immutable approved blocking and never crosses a prop reveal",async t=>{
    const f=await fixture(t);
    const bp=await f.load();
    bp.shots[1].prop_continuity=[];
    delete bp.reveal_shot_id;
    await f.save(f.file,bp);
    await f.bind({review:async()=>({approved:true,evidence:"clear"})});
    const rel="02_keyframes/kf_A.jpg";
    await f.save(path.join(f.root,rel),"wide");
    await f.save(path.join(f.root,"04_qc_reports/scene_qc.json"),{scenes:[{
        id:"A",status:"locked",score:97,findings:[],imagePath:rel,imageSha256:sha("wide"),
    }]});
    const opts={targets:new Set(["B"]),autoLayoutAnchors:true};
    assert.equal((await f.bind({targets:opts.targets})).scenes[1].layoutAnchor,undefined);
    assert.equal((await f.bind(opts)).scenes[1].layoutAnchor?.id,"blocking-layout:A");
    assert.match((await f.load()).shots[1].continuity_prompt,/ONLY for seating/);
    bp.shots[1].prop_continuity=[{id:"case",before:"open",holder:"a"}];
    bp.reveal_shot_id="B";
    await f.save(f.file,bp);
    assert.equal((await f.bind(opts)).scenes[1].layoutAnchor,undefined);
    bp.shots[1].prop_continuity=[];
    delete bp.reveal_shot_id;
    await f.save(f.file,bp);
    await f.save(path.join(f.root,rel),"stale");
    assert.equal((await f.bind(opts)).scenes[1].layoutAnchor,undefined);
});

test("fresh opt-in plans backward wait, not an unapproved reference, and survives rebind",async t=>{
    const f=await fixture(t);
    const bp=await f.load();
    bp.shots[1].prop_continuity=[];
    delete bp.reveal_shot_id;
    await f.save(f.file,bp);
    const opts={planLayoutDependencies:true,autoLayoutAnchors:true,review:async()=>({approved:true,evidence:"clear"})};
    const one=await f.bind(opts);
    assert.equal(one.scenes[1].layoutDependency,"A");
    assert.equal(one.scenes[1].layoutAnchor,undefined);
    assert.deepEqual((await f.load()).shots[1].depends_on,["A"]);
    assert.equal(one.scenes[2].layoutDependency,undefined);
    const resumed=await f.bind(opts);
    assert.equal(resumed.scenes[1].layoutDependency,"A");
    assert.deepEqual(resumed.needsReview,[]);
});

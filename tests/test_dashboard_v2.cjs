// Run: node tests/test_dashboard_v2.cjs. Offline: no browser or Router needed.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {File, Blob} = require("node:buffer");
const html = fs.readFileSync(path.join(__dirname, "../src/muse2api/web/dashboard.html"), "utf8");
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes("function accountMedia("));
assert.ok(script);
new vm.Script(script);
function part(start,end) {
  const a = script.indexOf(start), b = script.indexOf(end,a+1);
  assert.ok(a >= 0 && b > a, start);
  return script.slice(a,b);
}

const context = {
  esc: String, fullTime:n => "ts:" + n, countdown:String, fmtMs:String,
  window:{addEventListener(){}}, Blob,File,URL,AbortSignal,crypto:require("node:crypto").webcrypto,location:{origin:"https://dashboard.invalid"},
  sessionStorage: {getItem: () => context.stored, setItem:(_,x) => {context.stored=x;}, removeItem:() => {delete context.stored;}},
  updateComposer() {}, getKey:() => "credential-fixture", AuthError:class extends Error {},
  readDataUrl:async blob => "data:;base64," + Buffer.from(await blob.arrayBuffer()).toString("base64"),
  addMedia:(_,url) => context.outputs.push(url), outputs:[], setTimeout:callback => callback(),
};
vm.createContext(context);
vm.runInContext([
  part("  const isQuota", "  // ---- quota & expiry helpers"),
  part("  // ---- Test API: pure", "  // ---- Test API: browser integration"),
  part("  const PENDING_SLOT", "  function reportMediaError"),
].join("\n"),context);

const video = {mode:"video",model:"muse-video-2.0",duration:30,ratio:"9:16"};
const image = {mode:"image",model:"muse-image-2.0",duration:null,ratio:"1:1"};
const legacy = {mode:"video",model:"muse-video",duration:5,ratio:"9:16"};
const promptVideo = {...video,duration:null};
assert.equal(context.readSeconds(""),null);
assert.equal(context.readSeconds("10"),10);
assert.ok(Number.isNaN(context.readSeconds("invalid")));
const parsed = (d,raw) => JSON.parse(JSON.stringify(context.resolvedVideoTime(d,raw)));
assert.deepEqual(parsed(promptVideo,{duration:30,requested_duration:30,duration_source:"prompt"}),{duration:30,durationSource:"prompt"});
assert.deepEqual(parsed(promptVideo,{duration:null,requested_duration:null,duration_source:"auto"}),{duration:null,durationSource:"auto"});
assert.deepEqual(parsed(video,{duration:30,duration_source:"both"}),{duration:30,durationSource:"both"});
assert.deepEqual(parsed(video,{duration:30,duration_source:"api"}),{duration:30,durationSource:"api"});
for (const [draft, raw] of [[video,{duration:null,duration_source:"auto"}],
  [promptVideo,{duration:30}], [promptVideo,{duration:10,duration_source:"api"}],
  [promptVideo,{duration:0,duration_source:"auto"}], [promptVideo,{duration:30,requested_duration:10,duration_source:"prompt"}],
  [promptVideo,{duration:31,duration_source:"prompt"}], [video,{duration:20,duration_source:"both"}]]) {
  assert.throws(() => parsed(draft,raw), /Không gửi/);
}
assert.match(context.timeDescription(30,"prompt"),/Đã nhận 30 giây từ prompt/);
assert.equal(context.timeDescription(null,"auto"),"Muse tự chọn thời lượng");
const types = {image:"image/jpeg",video:"video/mp4",audio:"audio/wav"};
const file = (kind="image",role="reference") => ({kind, role, name:"sensitive-label",duration:1,
  file:{type:types[kind],size:400,name:"sensitive-filename"}});
const refs = [file("image","first_frame"),file("video","motion"),file("audio","voice"),file("image","wardrobe"),file("video","previous_video")];
const models = [video,image].map(d => ({id:d.model,kind:d.mode,available:true,verification:"mock"}));
const mock = {driver:"mock",models};
const problem = (d, files=[], snapshot=mock) => context.draftProblem(d,files,snapshot);
const many = (kind,n) => Array.from({length:n}, () => file(kind));
assert.equal(problem(legacy,[file()]),"");
assert.equal(problem(legacy,many("image",10)),"");
assert.match(problem(legacy,many("image",11)),/Tối đa 10/);
assert.equal(problem({...image,model:"muse-image"},many("image",4)),"");
assert.equal(problem({...image,model:"muse-image"},many("image",10)),"");
assert.match(problem({...image,model:"muse-image"},many("image",11)),/Tối đa 10/);
for (const duration of [3,4,10,15,20,30,31,6.5,"10"]) {
  assert.equal(!problem({...video,duration}),[4,10,15,20,30].includes(duration));
}
for (const ratio of ["1:1","9:16","16:9","3:4","4:3","21:9"]) assert.equal(problem({...video,ratio}),"");
assert.ok(problem({...video,ratio:"2:1"}));
for (const [kind,n] of [["image",10],["audio",5],["video",5]]) {
  assert.equal(problem(video,many(kind,n)),"");
  assert.ok(problem(video,many(kind,n+1)));
}
assert.equal(problem(video,refs),"");
assert.ok(problem(video,[...many("image",10),file("audio")]));
assert.ok(problem(image,[file("audio")]));
assert.ok(problem(image,[file("image","first_frame")]));
assert.ok(problem(video,[file(),file("image","first_frame")]));
assert.ok(problem(video,[file("video","previous_video"),file("video","previous_video")]));
assert.ok(problem(video,[file("video","character")]));
assert.ok(problem(video,[{...file(),name:"folder/secret"}]));
assert.ok(problem(video,[{...file("video"),duration:61}]));
assert.ok(problem(video,Array.from({length:3},()=>({...file("audio"),duration:41}))));
assert.ok(problem(video,[{...file(),file:{type:"image/jpeg",size:21*1024*1024}}]));
assert.ok(problem(video,many("image",6).map(f => ({...f,file:{type:"image/jpeg",size:18*1024*1024}}))));
assert.ok(problem(video,[{...file(),file:{type:"image/svg+xml",size:100}}]));
assert.ok(problem(video,[file()],null));
assert.ok(problem(video,[file()],{...mock,driver:"browser"}));
assert.ok(problem(video,refs,{...mock,models:[...mock.models,...mock.models]}));

const proof = {kinds:refs.map(f=>f.kind), roles:refs.map(f=>f.role), mimes:refs.map(f=>f.file.type),
  duration:30,ratio:"9:16",images:2,audios:1,videos:2,max_bytes:refs.map(()=>401),
  max_duration_seconds:refs.map(f=>f.kind==="image"?null:1)};
const account = (combo=proof,change={}) => ({enabled:true,status:"active",
  readiness:{state:"eligible",media_capabilities:{[video.model]:{state:"verified",source:"generation",
    checked_at:123,dispatchable:true,combinations:[combo],...change}}}});
const live = (...accounts) => ({driver:"browser",models:models.map(m=>({...m,verification:"verified"})),accounts});
assert.equal(problem(video,refs,live(account())),"");
assert.equal(problem(promptVideo,refs,live(account())),"");
assert.match(problem(promptVideo,refs,{...live(account()),capabilities:{video_v2:false}}),/chưa có bộ kết nối/);
assert.match(problem(promptVideo,refs,{...live(account()),capabilities:{video_v2:true},
  models:models.map(m=>({...m,available:false,verification:"unverified"}))}),/Đã có kết nối V2/);
for (const state of ["ui_seen","unsupported","auto_only","temporary_error","untested"]) {
  assert.ok(problem(video,refs,live(account(proof,{state}))));
}
for (const change of [{source:"composer"},{dispatchable:false},{checked_at:0}]) {
  assert.ok(problem(video,refs,live(account(proof,change))));
}
for (const change of [{enabled:false},{status:"invalid"},{status:"cooling"}]) {
  assert.ok(problem(video,refs,live({...account(),...change})));
}
const expired = {status:"cooling", cooldown_until: Date.now()/1000 - 30};
const restored = {...account(), ...expired};
assert.equal(problem(video,refs,live(restored)),"");
assert.match(context.accountMedia(restored),/1 tổ hợp đã xác minh/);
for (const a of [
  {...restored, cooldown_until:Date.now()/1000 + 600},
  {...account(proof,{dispatchable:false}), ...expired},
  {...account(proof,{dispatchable:undefined}), ...expired},
]) {
  assert.ok(problem(video,refs,live(a)));
  assert.doesNotMatch(context.accountMedia(a),/tổ hợp đã xác minh/);
  assert.match(context.accountMedia(a),/Chưa thể phân phối/);
}
for (const change of [{ratio:null},{duration:10},{images:1},{roles:[]},{kinds:[]},{mimes:[]},
  {max_duration_seconds:refs.map(()=>0.5)},{max_bytes:refs.map(()=>399)}]) {
  assert.ok(problem(video,refs,live(account({...proof,...change}))));
}
assert.ok(problem(video,refs,live(account({...proof,duration:10}),account({...proof,ratio:"16:9"}))));
assert.ok(problem(video,[refs[0],refs[2],refs[1],...refs.slice(3)],live(account())));
assert.match(context.accountMedia(account()),/Đã chạy thật[\s\S]*ts:123/);
assert.match(context.accountMedia(account(proof,{state:"auto_only"})),/Auto, chưa rõ model/);
assert.doesNotMatch(context.accountMedia(account(proof,{state:"ui_seen",source:"composer"})),/Đã chạy thật/);
assert.doesNotMatch(context.accountMedia(account(proof,{state:"<secret>",source:"secret",ratios:["secret"],durations:["secret"],file_inputs:["secret"]})),/secret/);
const profile = {enabled:true,status:"invalid",readiness:{state:"profile_required",reason:"profile_required"}};
assert.match(context.accountReadiness(profile),/Cần hoàn tất hồ sơ Muse/);
assert.doesNotMatch(context.accountReadiness(profile),/Đăng nhập lại/);
assert.match(context.accState(profile,0).label,/hoàn tất hồ sơ/);
assert.match(context.poolAvailability({state:"unavailable",reason:"profile_required"}),/hoàn tất hồ sơ/);

const sample = context.sampleRequest(video,refs);
const sampleCurl = context.sampleCurl(video,refs);
assert.match(sampleCurl,/curl -q.*<ROUTER_BASE_URL>\/videos/);
assert.doesNotMatch(sampleCurl,/sensitive|credential-fixture/);
assert.match(sample,/Authorization: Bearer <API_KEY>/);
assert.doesNotMatch(sample,/sensitive|credential|base64|https:|sk-/);
assert.doesNotMatch(html,/Bearer \$\{(?:\$\("#cn-key"\)|esc\(res.api_key)/);
const body = JSON.parse(sample.split("\n\n")[1]);
assert.equal(body.duration,30);
const originalPrompt = "  Tạo video dài 30 giây.\nChỉ kiểm thử.  ";
for (const draft of [promptVideo,{...legacy,duration:null}]) {
  const decoded = context.mediaBody(draft,[refs[0]],originalPrompt,()=>"untouched");
  assert.equal(decoded.prompt,originalPrompt);
  assert.ok(!Object.hasOwn(decoded,"duration") && !Object.hasOwn(decoded,"seconds"));
  const sample = JSON.parse(context.sampleRequest(draft,[refs[0]]).split("\n\n")[1]);
  assert.ok(!Object.hasOwn(sample,"duration") && !Object.hasOwn(sample,"seconds"));
}
assert.match(context.sampleRequest(promptVideo,[refs[0]]),/Tạo video dài 30 giây/);
assert.deepEqual(body.reference_images.map(x=>x.order),[0,3]);
assert.equal(body.reference_videos[0].order,1);
assert.equal(body.reference_audios[0].role,"voice");
assert.equal(body.previous_video.order,4);
assert.equal(context.mediaBody(legacy,[{...file(),role:"first_frame"}],"text",()=>"frame").image,"frame");
assert.equal(context.mediaBody(image,[],"text",()=>"").async,true);
assert.equal(context.localOutputUrl("https://example.invalid/not-media"),null);
assert.equal(context.localOutputUrl("https://example.invalid/v1/media/vid_X.mp4?token=private"),"/v1/media/vid_X.mp4");

async function run() {
  const bytes = Buffer.alloc(3*1024*1024+17,9);
  const original = new File([bytes],"private.jpg",{type:"image/jpeg"});
  const encoded = await context.encodeMediaBody({prompt:'A" B\\C', reference_images:[{source:original,order:0}]});
  const packet = JSON.parse(await encoded.text());
  assert.equal(packet.prompt,'A" B\\C');
  assert.ok(Buffer.from(packet.reference_images[0].source.split(",")[1],"base64").equals(bytes));
  const key = context.receiptKey();
  const r = {mode:"video",model:video.model,duration:30,durationSource:"prompt",count:0,key};
  const out = {body:{},box:{}};
  const events = [];
  const task = {id:"task_abc",model:r.model,status:"running"};
  const success = {...task,status:"succeeded",requested_model:r.model,actual_model:r.model,verification:"verified",
    requested_duration:30,duration_source:"prompt",actual_duration:30,
    reference_receipts:[],result:{url:"/v1/media/vid_X.mp4",duration:30,fps:24,width:720,height:1280,audio:true}};
  const ok = data => ({ok:true,status:200,json:async()=>data});
  const data = Buffer.from("resultV2");
  success.output_check = {size:data.length,sha256:require("node:crypto").createHash("sha256").update(data).digest("hex")};
  context.fetch = async (path,req) => {
    if (path === "/v1/jobs/task_abc/result") {
      assert.equal(req.redirect,"error");
      assert.equal(req.credentials,"omit");
      assert.equal(req.headers.Authorization,"Bearer credential-fixture");
      events.push(["GET",path]);
      return new Response(data,{headers:{"Content-Type":"video/mp4","Content-Length":String(data.length),
      "X-Muse-SHA256":success.output_check.sha256,"X-Muse-Artifact-State":"verified"}});
    }
    assert.equal(req.headers["Idempotency-Key"],key);
    events.push([req.method,path]);
    if (req.method === "POST") throw new TypeError("simulated disconnect");
    if (path.endsWith("/by-key/current")) return ok(task);
    return ok(success);
  };
  await context.runMedia(r,out,encoded,"credential-fixture");
  assert.deepEqual(events,[["POST","/v1/videos"],["GET","/v1/videos/by-key/current"],["GET","/v1/videos/task_abc"],["GET","/v1/jobs/task_abc/result"]]);
  assert.match(context.outputs[0],/^blob:/);
  assert.equal(context.outputs.length,1);
  assert.equal(context.readPending(),null);
  assert.match(out.body.textContent,/Đã nhận 30 giây từ prompt.*30s.*24 fps.*Có âm thanh/);
  for (const change of [{verification:"mock"}, {actual_model:"muse-video"}, {reference_receipts:null},
    {requested_model:"muse-video"}, {duration_source:"api"}, {requested_duration:null}, {result:{...success.result,duration:10}}]) {
    context.fetch = async () => ok({...success,...change});
    await assert.rejects(context.runMedia(r,out,encoded,"credential-fixture"));
    assert.equal(context.outputs.length,1);
  }
  context.fetch = async (path) => path.startsWith("/v1/jobs/") ?
    new Response(Buffer.from("badBytes"),{headers:{"Content-Type":"video/mp4","Content-Length":String(data.length),
      "X-Muse-SHA256":success.output_check.sha256,"X-Muse-Artifact-State":"verified"}}) : ok(success);
  await assert.rejects(context.runMedia(r,out,encoded,"credential-fixture"),/SHA-256/);
  assert.equal(context.outputs.length,1);
  assert.ok(context.readPending());
  context.fetch = async () => ok({...task,status:"failed",execution:{state:"paused_unknown"},error:{code:"media_submission_unknown"}});
  await assert.rejects(context.runMedia(r,out,encoded,"credential-fixture"),/đối soát/);
  assert.doesNotMatch(context.stored,/private|credential|"prompt":|base64/);
  const held = context.readPending();
  assert.equal(held.id,task.id);
  context.fetch = async (_,req) => {
    assert.equal(req.method,"GET");
    return ok({...success,id:"task_wrong"});
  };
  await assert.rejects(context.runMedia(held,out,null,"credential-fixture"),/Không xác nhận/);
  assert.equal(context.readPending().id,task.id);
  context.fetch = async () => ok({...task,status:"failed",output_check:{duration:10},
    error:{code:"output_duration_mismatch",message:"secret"}});
  await assert.rejects(context.runMedia(held,out,null,"credential-fixture"),e => /30 giây.*10s/.test(e.message) && !/secret/.test(e.message));
  assert.equal(context.readPending(),null);
  assert.equal(context.outputs.length,1);
  const auto = {...r,duration:null,durationSource:"auto",key:context.receiptKey()};
  const autoTask = {...success,requested_duration:null,duration_source:"auto",actual_duration:12,
    result:{...success.result,duration:12,audio:false}};
  const heldAndGood = (path) => path.startsWith("/v1/jobs/")
    ? new Response(data,{headers:{"Content-Type":"video/mp4","Content-Length":String(data.length),
      "X-Muse-SHA256":success.output_check.sha256,"X-Muse-Artifact-State":"verified"}}) : ok(autoTask);
  context.rememberMedia(auto);
  assert.equal(context.readPending().durationSource,"auto");
  assert.equal(context.readPending().duration,null);
  context.fetch = async (path,req) => {
    assert.notEqual(req.method,"POST");
    return heldAndGood(path);
  };
  await context.runMedia(auto,out,null,"credential-fixture");
  assert.match(out.body.textContent,/Muse tự chọn thời lượng.*12s.*Không có âm thanh/);
  assert.equal(context.outputs.length,2);
  console.log("Dashboard V2: profiles, gates, prompt/auto/manual duration, mixed order, templates, encoding, tracking and reconciliation passed.");
}
run().catch(e => { console.error(e.message.slice(0,200)); process.exitCode = 1; });

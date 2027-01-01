const fs=require("node:fs"), vm=require("node:vm"), assert=require("node:assert/strict");
const path=require("node:path");
const html=fs.readFileSync(path.join(__dirname,"../src/muse2api/web/dashboard.html"), "utf8");
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
for(const script of scripts) new vm.Script(script);
const script=scripts.find(s=>s.includes("function accountReadiness"));
assert.ok(script);
const section=script.slice(script.indexOf("  const isQuota"), script.indexOf("  // ---- quota & expiry helpers"));
const ctx={fullTime:x=>"ts:"+x,esc:String,countdown:x=>"secs:"+x};vm.createContext(ctx);
vm.runInContext(section+"; Object.assign(globalThis,{accState,accountReadiness,poolAvailability});",ctx);
const ramHeld = {readiness:{deferred_reason:"ram"}};
assert.match(ctx.poolAvailability({state:"unknown",reason:"unknown"},[ramHeld,ramHeld]),/2 tài khoản đang chờ kiểm tra do thiếu RAM/);
assert.equal(ctx.poolAvailability({state:"ready"},[ramHeld]),"");
assert.doesNotMatch(ctx.poolAvailability({state:"unknown",reason:"network"},[ramHeld]),/thiếu RAM/);
const readiness={state:"unknown",reason:"network",checked_at:100,next_probe_at:120,last_recovered_at:90};
assert.equal(ctx.accState({enabled:true,readiness},101).key,"unknown");
assert.match(ctx.accountReadiness({enabled:true,readiness}),/ts:100.*\n.*ts:120.*\n.*ts:90/);
assert.match(ctx.accountReadiness({enabled:true,readiness}),/Không kết luận tài khoản lỗi/);
assert.equal(ctx.accState({enabled:false,readiness:{state:"eligible"}},101).key,"disabled");
assert.doesNotMatch(ctx.accountReadiness({enabled:false,readiness}),/ts:120/);
assert.equal(ctx.accState({enabled:true,status:"invalid",readiness:{state:"eligible"}},101).key,"invalid");
assert.equal(ctx.accState({enabled:true,status:"cooling",cooldown_until:150,readiness:{state:"eligible"}},101).key,"cooling");
// Out of video quota: hidden until Muse confirms, also after the countdown ended.
assert.equal(ctx.accState({enabled:true,status:"cooling",cooldown_until:50,meta:{video_hold:{source:"error"}},readiness:{state:"eligible"}},101).key,"quota");
assert.match(ctx.poolAvailability({state:"unavailable",reason:"provider",retry_after_seconds:30}),/gián đoạn dịch vụ Muse.*secs:30/);
assert.doesNotMatch(ctx.poolAvailability({state:"unknown",reason:"COOKIE=secret"}),/secret/);
assert.doesNotMatch(ctx.accountReadiness({enabled:true,readiness:{state:"<script>secret",reason:"token=secret",last_error:"cookie=secret"}}),/secret/);
console.log("Dashboard script syntax + account and pool readiness fixtures passed.");
assert.match(ctx.accountReadiness({enabled:true,status:"invalid",last_error:"HTTP 401",readiness}),/HTTP 401.*Đăng nhập lại/);
assert.doesNotMatch(ctx.accountReadiness({enabled:true,status:"invalid",readiness}),/Không kết luận/);
for(const [enabled,status,state,css] of [[true,"active","eligible","session-ready"],[true,"invalid","unknown","session-error"],[true,"active","unknown","session-wait"],[false,"active","eligible","session-off"]]){
  assert.ok(ctx.accountReadiness({enabled,status,readiness:{state}}).includes("reason "+css));
}
const badges=script.slice(script.indexOf("  function swarmStatusBadge"),script.indexOf("  function fmtElapsedSec"));
vm.runInContext(badges,ctx);
assert.match(ctx.swarmStatusBadge({status:"started",stage:"queued"}),/đang xếp hàng/);
assert.match(ctx.swarmStatusBadge({status:"failed",stage:"queued"}),/lỗi/);

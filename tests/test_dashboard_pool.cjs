// Run offline: node --test tests/test_dashboard_pool.cjs
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const page = fs.readFileSync(path.join(__dirname,"../src/muse2api/web/dashboard.html"),"utf8");
const script = [...page.matchAll(/<script>([\s\S]+?)<\/script>/g)].map(m => m[1]).find(s => s.includes("function probePanel("));
function part(start,end) {
  const a = script.indexOf(start), b = script.indexOf(end,a+1);
  assert.ok(a>=0 && b>a,start);
  return script.slice(a,b);
}
const pool = vm.createContext({
  esc: String, fullTime: n => "ts:"+n, countdown:n => "s:"+n, now:() => 2000,
  performance:{now:() => 13000}, poolView:{meta:{server_time:100},tick:1000,pending:new Set()},
  toast(){}, renderAccounts(){}, loadAccounts(){},
});
vm.runInContext([
  part("  const isQuota", "  // ---- quota & expiry helpers"),
  part("  function poolClock(", "  function refreshProbeTimers("),
  part("  async function changeProbe(", "  function accountCard("),
  "globalThis.filters=poolFilters;globalThis.foldName=foldName;",
].join("\n"), pool);
const acc = r => ({
  id:"B", label:"Phiên B", enabled:true, status:"active",
  readiness:{video_ready:true, state:"eligible", fresh:true, checked_at:90, next_probe_at:120,...r},
});

test("account counts use routing flags, not a sum of overlapping states or stream counts", () => {
  const list = [acc({video_ready:false,video_blocked:true}), acc({busy:true,inflight:3}), acc({manual:true,overdue:true}), acc({probing:true,overdue:true,video_ready:false})];
  const count = k => list.filter(pool.filters[k][1]).length;
  assert.deepEqual(["all","busy","video","waiting","overdue","probing"].map(count),[4,1,2,2,2,1]);
  assert.equal(pool.probePhase(list[1],100).phase,"busy");
  assert.equal(pool.foldName("  PHIÊN ĐẦU  "),"phien dau");
  assert.match(pool.probePanel(list[0],100,false,false),/Phiên hợp lệ · Video tạm khóa/);
});

test("local countdown uses the server delta and explains delay", () => {
  assert.equal(pool.poolClock(),112);
  pool.poolView.tick = 13000;
  assert.equal(pool.poolClock(),100);
  assert.equal(pool.probeClock(acc({failures:1}),108),"Thử lại sau 12 giây");
  assert.equal(pool.probeClock(acc({}),121),"Đã đến hạn · chờ tài nguyên");
  assert.equal(pool.probeClock(acc({deferred_reason:"customers"}),121),"Đang ưu tiên khách");
  assert.match(pool.probeClock(acc({paused:true}),121),/tạm dừng/);
  assert.match(pool.probeClock(acc({probing:true}),121),/đang mở/);
  assert.doesNotMatch(pool.probeClock(acc({overdue:true}),119),/sau/);
});

test("status, guidance and history use bounded numeric fields + known codes only", () => {
  for (const [name,phase,pattern] of [
    ["signed_out","login",/Đăng nhập lại/],["profile_required","waiting",/hoàn tất hồ sơ/],
    ["challenge","waiting",/CAPTCHA/],["unknown","waiting",/Mất kết nối mạng/],
  ]) {
    const a = acc({state:name,video_ready:false,reason:"network",evidence:{challenge_ui:true}});
    assert.equal(pool.probePhase(a,100).phase,phase);
    assert.match(pool.probePanel(a,100,true,false),pattern);
  }
  const raw = "<img src=x onerror=alert(1)>secret";
  const a = acc({reason:raw, state:raw, deferred_reason:raw, failures:raw, inflight:raw,
    history:[{event:"deferred",reason:"ram",at:19},{event:"generation",at:91,reason:raw},{event:raw,at:raw}]});
  const panel = pool.probePanel(a,100,true,false);
  assert.match(panel,/Hoãn · Thiếu RAM/);
  assert.match(panel,/Tạo thành công/);
  assert.doesNotMatch(panel,/secret|<img|Muse tải chậm/);
  assert.equal(pool.probePhase({...a,enabled:false},100).phase,"off");
});

test("pausing does not disable a still valid account or indefinitely extend evidence", () => {
  const a = acc({paused:true});
  const panel = pool.probePanel(a,100,true,false);
  assert.match(panel,/data-act="probe-resume"/);
  assert.match(panel,/vẫn hết hạn/);
  assert.match(panel,/data-act="probe" [^>]*disabled/);
  assert.equal(pool.filters.video[1](a),true);
  assert.equal(pool.filters.video[1](acc({expired:true,fresh:false,video_ready:false,paused:true})),false);
});

test("same-tab concurrent clicks coalesce and only enqueue, pause, resume", async () => {
  const requests = [], a = {...acc({}), id:"B/test"};
  pool.api = async (url,opts) => {
    requests.push([url,opts.method,opts.body]);
    return {ok:true,changed:true};
  };
  for (const act of ["probe","probe-pause","probe-resume"]) {
    await Promise.all(Array.from({length:5}, () => pool.changeProbe(a,act,{})));
  }
  assert.deepEqual(requests,["probe","probe/pause","probe/resume"].map(op=>["/admin/accounts/B%2Ftest/"+op,"POST",undefined]));
  assert.equal(pool.poolView.pending.size,0);
  pool.api = async () => { throw new Error("failure"); };
  const btn = {};
  await assert.rejects(pool.changeProbe(a,"probe",btn),/failure/);
  assert.equal(pool.poolView.pending.size,0);
  assert.equal(btn.disabled,false);
});

test("refreshing a managed pool with no cached quotas never asks the provider", async () => {
  const requests = [];
  pool.state = {page:"accounts",accounts:[acc({})],history:{}};
  pool.loadPoolSummary = async () => {};
  pool.api = async url => {requests.push(url);return {data:[]};};
  vm.runInContext(part("  const quotaTried", '  $("#accounts").addEventListener("change"'), pool);
  await pool.loadAccountsPage();
  await pool.loadAccountsPage();
  assert.deepEqual(requests,["/admin/requests?account_id=B&limit=20&hide_polls=true"]);
});

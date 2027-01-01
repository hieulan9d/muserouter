// Run offline: node --test tests/test_dashboard_groups.cjs
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const page = fs.readFileSync(path.join(__dirname,"../src/muse2api/web/dashboard.html"),"utf8");
const script = [...page.matchAll(/<script>([\s\S]+?)<\/script>/g)].map(m => m[1]).find(s => s.includes("function accGroup("));
const part = (a,b) => script.slice(script.indexOf(a), script.indexOf(b, script.indexOf(a)));
const T = 1e6;
const ctx = vm.createContext({poolClock: () => T});
vm.runInContext(part("  const isQuota","  const readinessReasons") + part("  function geminiOut(","  const holdReasons") +
  ";globalThis.g={accGroup,accGroups,poolFilter};", ctx);
const {accGroup, accGroups, poolFilter} = ctx.g;
const acc = (over = {}, ready = {}, meta = {}) => ({enabled:true, status:"active", cooldown_until:0, last_error:null,
  readiness:{state:"eligible", ...ready}, meta, ...over});
const told = (limited, age = 60) => ({video_recovery:{limited, checked_at:T - age}});

test("every account lands in exactly one known group", () => {
  const cases = [
    ["ok", acc({}, {}, told(false))],
    ["ok", acc({}, {}, {...told(null), video_success_at:[T - 30]})],
    ["unsure", acc({}, {}, told(null))],
    ["unsure", acc({}, {}, told(false, 3 * 86400))],
    ["unsure", acc()],
    ["out", acc({}, {}, {...told(false), video_hold:{until:T - 5}})],
    ["out", acc({status:"cooling", cooldown_until:T + 9, last_error:"weekly video limit"})],
    ["rest", acc({status:"cooling", cooldown_until:T + 9, last_error:"timeout"})],
    ["rest", acc({}, {video_blocked:true}, told(false))],
    ["login", acc({status:"invalid"})],
    ["login", acc({}, {state:"signed_out"})],
    ["login", acc({status:"invalid"}, {edit_reserved:true})],
    ["verify", acc({}, {state:"challenge"})],
    ["verify", acc({}, {state:"profile_required"})],
    ["verify", acc({}, {state:"unknown"})],
    ["vm", acc({}, {}, {...told(false), vm_state:"DISABLED"})],
    ["edit", acc({}, {edit_reserved:true})],
    ["off", acc({enabled:false, status:"invalid"})],
  ];
  for (const [want, a] of cases) {
    assert.equal(accGroup(a, T), want, JSON.stringify(a));
    assert.deepEqual(Object.keys(accGroups).filter(k => poolFilter("g:" + k)(a)), [want]);
  }
});

test("a saved filter that no longer exists is refused", () => {
  assert.equal(poolFilter("g:nope"), null);
  assert.equal(poolFilter("constructor"), null);
  assert.equal(poolFilter("all")(acc()), true);
});

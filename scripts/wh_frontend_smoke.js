#!/usr/bin/env node
/* 五页巡 · 无浏览器前端运行时冒烟：
 * 在 vm + 最小 DOM 桩中执行真实 common.js / 各页面 JS，
 * 用与后端契约同形的 fetch 桩驱动启动链与关键点击，捕获 ReferenceError/TypeError 等运行时错误。
 * 用法：node scripts/wh_frontend_smoke.js   退出码 0=全部页面冒烟通过。 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const FRONT = path.resolve(__dirname, "..", "frontend");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const runtimeErrors = [];
process.on("unhandledRejection", (e) => { runtimeErrors.push("unhandledRejection: " + (e && e.stack || e)); console.error("!! unhandledRejection:", e && e.stack || e); });
process.on("uncaughtException", (e) => { runtimeErrors.push("uncaughtException: " + (e && e.stack || e)); console.error("!! uncaughtException:", e && e.stack || e); });

function makeClassList() {
  const set = new Set();
  return {
    add: (c) => set.add(c),
    remove: (c) => set.delete(c),
    toggle: (c, force) => { const on = force === undefined ? !set.has(c) : !!force; if (on) set.add(c); else set.delete(c); return on; },
    contains: (c) => set.has(c),
    _set: set,
  };
}

function makeEl(id) {
  return {
    id, style: {}, dataset: {}, value: "", textContent: "", innerHTML: "", title: "",
    className: "", disabled: false,
    classList: makeClassList(),
    _listeners: {},
    addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    focus() {}, reset() {}, click() {},
    appendChild() {}, remove() {},
  };
}

function formalDetail(mn) {
  return {
    move_no: mn,
    movement: { id: 1, move_no: mn, status: "正式", handover_state: "formal", handover_reason: null },
    voucher: { voucher_no: "HV-UI-1", move_no: mn, state: "formal", completeness: "complete", slip_no: "JTB-UI-1" },
    seals: [
      { seal_no: "SEAL-L", move_no: mn, side: "left", side_label: "左侧", voucher_no: "HV-UI-1", state: "active", created_at: "2026-12-06T22:00:00+08:00" },
      { seal_no: "SEAL-R", move_no: mn, side: "right", side_label: "右侧", voucher_no: "HV-UI-1", state: "active", created_at: "2026-12-06T22:00:01+08:00" },
    ],
    slips: [{ slip_no: "JTB-UI-1", move_no: mn, voucher_no: "HV-UI-1", shift: "拉绍德封白班", state: "formal", note: "", created_at: "2026-12-06T22:00:02+08:00" }],
    attempts: [
      { attempt_no: "AT-1", result: "committed", reason: null, created_at: "2026-12-06T22:00:03+08:00" },
      { attempt_no: "AT-0", result: "rejected", reason: "工位封印缺侧：左侧、右侧", created_at: "2026-12-06T21:59:00+08:00" },
    ],
    rejection: null,
    seal_appendix: { missing_sides: [], present_sides: ["left", "right"], missing_labels: [], complete: true, missing_source: "persisted" },
    badge: { lit: true, state: "formal", label: "正式已交班" },
    counts: { seal_rows: 2, slip_rows: 1, formal_slip_rows: 1, attempts: 2 },
  };
}

function rejectedDetail(mn) {
  return {
    move_no: mn,
    movement: { id: 2, move_no: mn, status: "草稿", handover_state: "未交班", handover_reason: "工位封印缺侧：左侧、右侧" },
    voucher: null, seals: [], slips: [],
    attempts: [{ attempt_no: "AT-X", result: "rejected", reason: "工位封印缺侧：左侧、右侧", actor: "dispatcher", created_at: "2026-12-06T22:10:00+08:00" }],
    rejection: { attempt_no: "AT-X", reason: "工位封印缺侧：左侧、右侧", actor: "dispatcher", created_at: "2026-12-06T22:10:00+08:00", missing_sides: ["left", "right"] },
    seal_appendix: { missing_sides: ["left", "right"], present_sides: [], missing_labels: ["左侧", "右侧"], complete: false, missing_source: "attempt_ledger" },
    badge: { lit: false, state: "未交班", label: "未交班·已拒" },
    counts: { seal_rows: 0, slip_rows: 0, formal_slip_rows: 0, attempts: 1 },
  };
}

function fetchStub(urlStr, opts) {
  const u = new URL(urlStr, "http://smoke.local");
  const p = u.pathname;
  const q = u.searchParams;
  const ref = q.get("ref") || q.get("move_no") || "";
  const json = (obj, status = 200) => Promise.resolve({ status, ok: status < 400, json: () => Promise.resolve(obj) });
  if (p === "/api/me") return json({ user: { username: "dispatcher", role: "dispatcher" } });
  if (p === "/api/gate/triage") return json({ items: [], count: 0 });
  if (p === "/api/gate/snapshot") return json({ readiness: { summary_zh: "冒烟", checks: [] } });
  if (p === "/api/gate/board") return json({ items: [], count: 0 });
  if (p === "/api/gate/handover") {
    if (ref === "MOVE-NOSEAL") return json({ ref, all_green: false, stats: {}, lamps: {
      movements: { ok: false, detail: "缺侧" }, hairs: { ok: false, detail: "不在集合" }, gate: { ok: false, detail: "门闩红" } } });
    if (ref === "MOVE-UI-1") return json({ ref, all_green: true, stats: { handed_plates: 1 }, lamps: {
      movements: { ok: true, detail: "齐套" }, hairs: { ok: true, detail: "放行" }, gate: { ok: true, detail: "联查一致" } } });
    return json({ ref: "", all_green: false, stats: { movement_plates: 1, handed_plates: 0, station_seal_rows: 0, formal_slip_rows: 0, attempt_committed: 0, attempt_rejected: 1 },
      plates: [{ move_no: "MOVE-01", ok: false, missing_sides: ["left", "right"], present_sides: [], detail: "主行在但未齐套" }],
      lamps: { movements: { ok: false, detail: "1 个未齐" }, hairs: { ok: false, detail: "未交班 1" }, gate: { ok: false, detail: "红 1" } } });
  }
  if (p === "/api/movements/handover" && (!opts || !opts.method || opts.method === "GET")) return json({ detail: ref === "MOVE-NOSEAL" ? rejectedDetail(ref) : formalDetail(ref || "MOVE-UI-1") });
  if (p === "/api/movements/seals") return json({ appendix: { required_sides: ["left", "right"], required_labels: ["左侧", "右侧"], plates: [
    { move_no: "MOVE-UI-1", seals: formalDetail("MOVE-UI-1").seals, latest_attempt_result: "committed", latest_reason: null, present_sides: ["left", "right"], missing_sides: [], missing_labels: [], complete: true, missing_source: "persisted", formal_voucher_no: "HV-UI-1" },
    { move_no: "MOVE-NOSEAL", seals: [], latest_attempt_result: "rejected", latest_reason: "工位封印缺侧：左侧、右侧", present_sides: [], missing_sides: ["left", "right"], missing_labels: ["左侧", "右侧"], complete: false, missing_source: "attempt_ledger", formal_voucher_no: null },
  ] } });
  if (p === "/api/movements/reconcile") return json({ reconcile: { title: "联查", checked_at: "2026-12-06T22:00:00+08:00", mismatch_count: 0, orphan_slips: 0, orphan_seals: 0,
    stats: { movement_plates: 2, station_seal_rows: 2, handover_slip_rows: 1, formal_slip_rows: 1, voucher_formal: 1, voucher_intent: 0, voucher_archived: 0, attempt_committed: 1, attempt_rejected: 1, archive_rows: 1, handed_plates: 1 },
    plates: [
      { move_no: "MOVE-UI-1", main: true, seal_rows: 2, slip_rows: 1, formal_slip_rows: 1, missing_sides: [], missing_labels: [], voucher_no: "HV-UI-1", voucher_state: "formal", badge_lit: true, consistent: true, issues: [] },
      { move_no: "MOVE-NOSEAL", main: true, seal_rows: 0, slip_rows: 0, formal_slip_rows: 0, missing_sides: ["left", "right"], missing_labels: ["左侧", "右侧"], voucher_no: null, voucher_state: null, badge_lit: false, consistent: true, issues: [] },
    ] } });
  if (p === "/api/movements/archive") return json({ items: [{ voucher_no: "HV-ARC-1", move_no: "MOVE-OLD", slip_no: "JTB-OLD", state: "archived", reason: "残件", actor: "dispatcher", archived_at: "2026-12-06T20:00:00+08:00" }] });
  if (p === "/api/movements") {
    if (opts && opts.method === "POST") return json({ item: { id: 1, move_no: "X" } });
    return json({ items: [{ id: 1, move_no: "MOVE-01", caliber: "CAL", qty: 1, status: "草稿", handover_state: "未交班", note: "种子" }] });
  }
  if (p === "/api/movements/summary") return json({ movements: 1 });
  if (p === "/api/hairs/selectable") return json({ count: 1, handed: ["MOVE-UI-1"], items: [{ id: 9, move_no: "MOVE-UI-1", caliber: "CAL-H", qty: 1, status: "正式", handover: { voucher_no: "HV-UI-1", slip_no: "JTB-UI-1", shift: "白班", promoted_at: "2026-12-06T22:00:00+08:00" } }] });
  if (p === "/api/hairs") return json(opts && opts.method === "POST" ? { item: {} } : { items: [{ id: 1, hair_no: "HAIR-SEED-1", move_no: "MOVE-01", spring_code: "SP-1", status: "试配", note: "种子" }] });
  if (p === "/api/hairs/summary") return json({});
  if (p === "/api/balances") return json(opts && opts.method === "POST" ? { item: {} } : { items: [{ id: 1, bal_no: "BAL-SEED-1", hair_no: "HAIR-SEED-1", amp_deg: 260, status: "装校", note: "种子" }] });
  if (p === "/api/balances/summary") return json({});
  if (p === "/api/logout") return json({ ok: true });
  // POST 交班域
  if (p === "/api/movements/handover" && opts && opts.method === "POST") return json({ ok: true, message: "交班齐套：凭证 HV-UI-1，计数 +1", voucher: { voucher_no: "HV-UI-1", state: "formal" }, counts: { seal_rows: 2, formal_slip_rows: 1 } });
  if (p === "/api/movements/handover/intent") return json({ ok: true, complete: true, voucher: { voucher_no: "HV-INT-1", state: "intent" }, message: "意图已物化" });
  if (p === "/api/movements/handover/promote") return json({ ok: true, message: "凭证 HV-INT-1 已升正", voucher: { voucher_no: "HV-INT-1", state: "formal" } });
  if (p === "/api/movements/handover/archive") return json({ ok: true, count: 1, archived: ["HV-INT-1"], message: "归档 1 份" });
  return json({});
}

function buildSandbox() {
  const ids = new Map();
  const document = {
    readyState: "complete",
    getElementById(id) { if (!ids.has(id)) ids.set(id, makeEl(id)); return ids.get(id); },
    querySelectorAll() { return []; },
    querySelector(sel) { if (String(sel).includes("name=\"move_no\"")) return makeEl("q-move"); return null; },
    addEventListener() {},
  };
  const storage = new Map();
  const sandbox = {
    console: { log() {}, info() {}, warn() {}, error: (...a) => runtimeErrors.push("console.error: " + a.map(String).join(" ")) },
    document,
    sessionStorage: { getItem: (k) => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)), removeItem: (k) => storage.delete(k) },
    location: { href: "" },
    fetch: (url, opts) => fetchStub(url, opts),
    setTimeout: (fn, ms) => setTimeout(fn, ms || 0),
    clearTimeout,
    alert: () => {},
    URL,
    Date,
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  return { sandbox, ids };
}

function runScript(sandbox, rel) {
  const code = fs.readFileSync(path.join(FRONT, rel), "utf8");
  vm.runInContext(code, sandbox, { filename: rel });
}

function flashError(ids) {
  const bar = ids.get("flash-bar");
  return bar && bar.classList._set.has("err") ? bar.textContent : null;
}

async function click(ids, id) {
  const el = ids.get(id);
  if (!el || typeof el.onclick !== "function") throw new Error(`元素 #${id} 没有绑定 onclick`);
  await el.onclick({ preventDefault() {} });
  await sleep(120);
}

async function smokePage(page, interactions) {
  const { sandbox, ids } = buildSandbox();
  runScript(sandbox, "js/common.js");
  runScript(sandbox, page.js);
  await sleep(600); // 启动链（boot/refresh/首屏加载）
  const problems = [];
  const fe = flashError(ids);
  if (fe) problems.push("启动期 flash 报错: " + fe);
  for (const step of interactions || []) {
    try { await step(ids); } catch (e) { problems.push(`交互 ${step.name || "?"} 抛错: ${e.stack || e}`); }
    const fe2 = flashError(ids);
    if (fe2) problems.push(`交互后 flash 报错: ${fe2}`);
  }
  return { problems, ids };
}

(async () => {
  let failed = 0;
  const report = (name, problems, checks) => {
    const ok = problems.length === 0 && checks.every((c) => c.pass);
    if (!ok) failed++;
    console.log(`\n[${ok ? "PASS" : "FAIL"}] ${name}`);
    for (const p of problems) console.log("   ! " + p);
    for (const c of checks) console.log(`   ${c.pass ? "✓" : "✗"} ${c.label}`);
  };

  // movements：启动灯板 + 载入正式详情 + 四个写口按钮路径 + 漏封印红态
  let loadedBadge = "";
  let loadedDetail = "";
  let rejectedBadge = "";
  let rejectedReason = "";
  let boardCardsHtml = "";
  {
    const r = await smokePage({ js: "js/pages/movements.js" }, [
      async (ids) => { ids.get("ho-move-no").value = "MOVE-UI-1"; await click(ids, "ho-load"); loadedBadge = ids.get("ho-badge-label").textContent; loadedDetail = ids.get("ho-detail").innerHTML; },
      async (ids) => { await click(ids, "ho-submit"); },
      async (ids) => { await click(ids, "ho-intent"); },
      async (ids) => { await click(ids, "ho-promote"); },
      async (ids) => { await click(ids, "ho-archive"); },
      async (ids) => { await click(ids, "ho-load-all"); boardCardsHtml = ids.get("ho-detail").innerHTML; },
      async (ids) => { ids.get("ho-move-no").value = "MOVE-NOSEAL"; await click(ids, "ho-load"); rejectedBadge = ids.get("ho-badge-label").textContent; rejectedReason = ids.get("ho-reason").innerHTML; },
    ]);
    const d = r.ids;
    report("movements.html 交班控制台", r.problems, [
      { label: "载入详情后正式徽文案=正式已交班", pass: loadedBadge === "正式已交班" },
      { label: "详情区渲染凭证/封印/账册", pass: loadedDetail.includes("HV-UI-1") && loadedDetail.includes("工位封印") },
      { label: "漏封印号牌：正式徽不亮且文案=未交班·已拒", pass: rejectedBadge === "未交班·已拒" && d.get("ho-badge").className.includes("off") },
      { label: "拒因钉显在入台详情（点名双侧缺）", pass: rejectedReason.includes("工位封印缺侧：左侧、右侧") },
      { label: "红态详情明示封印零行/交接条零行与账册 AT-X", pass: d.get("ho-detail").innerHTML.includes("封印零行") && d.get("ho-detail").innerHTML.includes("交接条零行") && d.get("ho-detail").innerHTML.includes("AT-X") },
      { label: "三灯渲染 3 张 lamp", pass: (d.get("ho-lamps").innerHTML.match(/class="lamp /g) || []).length === 3 },
      { label: "全部灯板卡片渲染（含 MOVE-01）", pass: boardCardsHtml.includes("MOVE-01") },
      { label: "在仓表渲染", pass: d.get("data-table").innerHTML.includes("MOVE-01") },
    ]);
  }

  // seals：附页 + 联查 + 归档
  {
    const r = await smokePage({ js: "js/pages/seals.js" }, [
      async (ids) => { ids.get("seal-ref").value = "MOVE-NOSEAL"; await click(ids, "btn-seal-query"); },
      async (ids) => { await click(ids, "btn-seal-all"); },
      async (ids) => { await click(ids, "btn-archive-refresh"); },
    ]);
    const d = r.ids;
    report("seals.html 封印附页", r.problems, [
      { label: "附页点出缺侧（左侧/右侧）", pass: d.get("seal-appendix").innerHTML.includes("左侧") && d.get("seal-appendix").innerHTML.includes("缺侧：左侧、右侧") },
      { label: "联查表 mismatch_count=0", pass: d.get("reconcile-box").innerHTML.includes("mismatch_count=0") },
      { label: "统计 tiles 渲染", pass: d.get("seal-stats").innerHTML.includes("主行号牌") },
      { label: "归档层快照渲染", pass: d.get("archive-box").innerHTML.includes("HV-ARC-1") },
      { label: "三灯渲染", pass: (d.get("seal-lamps").innerHTML.match(/class="lamp /g) || []).length === 3 },
    ]);
  }

  // hairs：候选集合（有候选模板）+ 刷新
  {
    const r = await smokePage({ js: "js/pages/hairs.js" }, [
      async (ids) => { await click(ids, "btn-selectable-refresh"); },
    ]);
    const d = r.ids;
    report("hairs.html 游丝选配候选", r.problems, [
      { label: "已交班候选卡片含 MOVE-UI-1", pass: d.get("selectable-box").innerHTML.includes("MOVE-UI-1") },
      { label: "候选附凭证号", pass: d.get("selectable-box").innerHTML.includes("HV-UI-1") },
      { label: "三灯渲染", pass: (d.get("hairs-lamp").innerHTML.match(/class="lamp /g) || []).length === 3 },
      { label: "在仓表渲染游丝行", pass: d.get("data-table").innerHTML.includes("HAIR-SEED-1") },
    ]);
  }

  // balances：交班痕双态（先绿后红，分别捕获）
  {
    let greenTrace = "";
    const r = await smokePage({ js: "js/pages/balances.js" }, [
      async (ids) => { ids.get("bal-ho-ref").value = "MOVE-UI-1"; await click(ids, "btn-bal-ho-query"); greenTrace = ids.get("bal-ho-trace").innerHTML; },
      async (ids) => { ids.get("bal-ho-ref").value = "MOVE-NOSEAL"; await click(ids, "btn-bal-ho-query"); },
    ]);
    const d = r.ids;
    report("balances.html 交班痕", r.problems, [
      { label: "齐套号牌显“见到交班痕”+凭证", pass: greenTrace.includes("见到交班痕") && greenTrace.includes("HV-UI-1") },
      { label: "缺件号牌显“未见交班痕”+缺侧", pass: d.get("bal-ho-trace").innerHTML.includes("未见交班痕") && d.get("bal-ho-trace").innerHTML.includes("右侧") },
      { label: "在仓表渲染摆轮行", pass: d.get("data-table").innerHTML.includes("BAL-SEED-1") },
    ]);
  }

  // 其余五个同构页：启动链不炸、表格渲染
  for (const [name, js] of [["rates.html", "js/pages/rates.js"], ["certs.html", "js/pages/certs.js"],
    ["isochrons.html", "js/pages/isochrons.js"], ["positions.html", "js/pages/positions.js"], ["temps.html", "js/pages/temps.js"]]) {
    const r = await smokePage({ js }, []);
    const d = r.ids;
    report(name, r.problems, [
      { label: "在仓表/空态已渲染", pass: d.get("data-table").innerHTML.length > 0 },
      { label: "汇总区已填充", pass: d.get("summary-box").textContent.length > 0 },
    ]);
  }

  await sleep(300);
  if (runtimeErrors.length) {
    failed++;
    console.log("\n[FAIL] 进程级运行时错误：\n" + runtimeErrors.join("\n"));
  }
  console.log("\n" + (failed ? `FRONTEND SMOKE FAILED: ${failed} 个页面/阶段失败` : "FRONTEND SMOKE PASSED: 9 个页面脚本运行时冒烟全部通过"));
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error("MAIN FATAL:", e && e.stack || e); process.exit(2); });

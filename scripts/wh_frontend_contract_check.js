#!/usr/bin/env node
/* 五页巡 · 前端 DOM 契约核对：JS 里 getElementById / $("id") 引用的元素必须在对应 HTML 中存在。
 * 用法：node scripts/wh_frontend_contract_check.js
 * 仅静态核对，不启动浏览器；退出码 0=全部命中，1=有缺失。 */
const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "frontend");
const pages = [
  ["movements.html", "js/pages/movements.js"],
  ["seals.html", "js/pages/seals.js"],
  ["hairs.html", "js/pages/hairs.js"],
  ["balances.html", "js/pages/balances.js"],
  ["rates.html", "js/pages/rates.js"],
  ["certs.html", "js/pages/certs.js"],
  ["isochrons.html", "js/pages/isochrons.js"],
  ["positions.html", "js/pages/positions.js"],
  ["temps.html", "js/pages/temps.js"],
];

let failures = 0;
const summary = [];

for (const [htmlName, jsRel] of pages) {
  const html = fs.readFileSync(path.join(ROOT, htmlName), "utf8");
  const js = fs.readFileSync(path.join(ROOT, jsRel), "utf8");
  const htmlIds = new Set([...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]));
  // 收集 JS 中 $('id') / getElementById('id') / getElementById("id")
  const refs = new Set();
  for (const m of js.matchAll(/\$\(\s*["']([A-Za-z0-9_-]+)["']\s*\)/g)) refs.add(m[1]);
  for (const m of js.matchAll(/getElementById\(\s*["']([A-Za-z0-9_-]+)["']\s*\)/g)) refs.add(m[1]);
  const missing = [...refs].filter((id) => !htmlIds.has(id));
  // 动态创建的 id（如无）不在此列；querySelector 选择器不检查
  if (missing.length) {
    failures += 1;
    summary.push(`[FAIL] ${htmlName} <- ${jsRel}: 缺失 id ${missing.join(", ")}`);
  } else {
    summary.push(`[OK]   ${htmlName} <- ${jsRel}: ${refs.size} 个 id 引用全部命中 (${[...refs].sort().join(", ")})`);
  }
  // 每个页面必须引入 common.js 与自己的页面脚本
  if (!html.includes("/static/js/common.js")) { failures += 1; summary.push(`[FAIL] ${htmlName} 未引入 common.js`); }
  if (!html.includes("/static/" + jsRel)) { failures += 1; summary.push(`[FAIL] ${htmlName} 未引入 ${jsRel}`); }
  // 导航必须含工位封印附页
  if (!html.includes('href="/seals.html"')) { failures += 1; summary.push(`[FAIL] ${htmlName} 导航缺少 /seals.html`); }
}

// 交班关键契约元素专项（工单验收场景）
const mvHtml = fs.readFileSync(path.join(ROOT, "movements.html"), "utf8");
for (const id of ["ho-move-no", "ho-load", "ho-badge", "ho-lamps", "ho-reason", "ho-seal-l", "ho-seal-r",
  "ho-slip-no", "ho-shift", "ho-submit", "ho-intent", "ho-promote", "ho-archive", "ho-detail"]) {
  if (!new RegExp(`id="${id}"`).test(mvHtml)) { failures += 1; summary.push(`[FAIL] movements.html 缺交班元素 #${id}`); }
}
const hairHtml = fs.readFileSync(path.join(ROOT, "hairs.html"), "utf8");
for (const id of ["selectable-box", "btn-selectable-refresh", "hairs-lamp"]) {
  if (!new RegExp(`id="${id}"`).test(hairHtml)) { failures += 1; summary.push(`[FAIL] hairs.html 缺选配候选元素 #${id}`); }
}
const balHtml = fs.readFileSync(path.join(ROOT, "balances.html"), "utf8");
for (const id of ["bal-ho-ref", "btn-bal-ho-query", "bal-ho-trace"]) {
  if (!new RegExp(`id="${id}"`).test(balHtml)) { failures += 1; summary.push(`[FAIL] balances.html 缺交班痕元素 #${id}`); }
}

console.log(summary.join("\n"));
console.log("\n" + (failures ? `CONTRACT CHECK FAILED: ${failures} 项` : "CONTRACT CHECK PASSED: 全部 DOM 契约命中"));
process.exit(failures ? 1 : 0);

/* 钟表游丝校准台 · 摆轮装校（含交班痕读口） */
(function () {
  const api = "/api/balances";
  const title = "摆轮装校";
  const $ = (id) => document.getElementById(id);

  async function refresh() {
    const rows = await WH.get(api);
    WH.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "bal_no", "hair_no", "amp_deg", "status", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  /* ===== 交班痕：装校读 movements_svc 详情，未齐则红牌 ===== */
  async function queryTrace() {
    const mn = $("bal-ho-ref").value.trim();
    const box = $("bal-ho-trace");
    if (!mn) { box.innerHTML = '<span class="chip warn">请输入机芯号牌</span>'; return; }
    box.innerHTML = '<span class="chip">查询中…</span>';
    const resp = await WH.get("/api/movements/handover?move_no=" + encodeURIComponent(mn));
    const d = resp.detail;
    if (d.badge.lit) {
      const slip = (d.slips || []).find((s) => s.state === "formal") || (d.slips || [])[0] || {};
      box.innerHTML =
        '<div class="ho-okbox"><b>见到交班痕 · 可接续装校：</b>' + WH.esc(d.badge.label) +
        '<div class="kv" style="margin-top:6px">' +
        "<div><b>正式凭证</b>" + WH.esc(d.voucher ? d.voucher.voucher_no : "") + "</div>" +
        "<div><b>交接条</b>" + WH.esc(slip.slip_no || "") + "（" + WH.esc(slip.shift || "") + "）</div>" +
        "<div><b>工位封印</b>" + d.counts.seal_rows + " 行 · " +
          WH.sideChips((d.seal_appendix || {}).missing_sides || [], (d.seal_appendix || {}).present_sides || []) + "</div>" +
        "<div><b>主行态</b>" + WH.esc(d.movement ? d.movement.status + " / " + (d.movement.handover_state || "未交班") : "无主行") + "</div>" +
        "</div></div>";
    } else {
      const reason = d.rejection ? d.rejection.reason
        : (d.seal_appendix && d.seal_appendix.missing_labels.length
          ? "工位封印缺侧：" + d.seal_appendix.missing_labels.join("、")
          : "主行在，但封印未落、交接条为空，下游选配仍当未交班");
      box.innerHTML =
        '<div class="ho-reason"><b>未见交班痕 · 摆轮装校不应接续：</b>' + WH.esc(d.badge.label) +
        "<br/>" + WH.esc(reason) +
        '<div style="margin-top:6px">' + WH.sideChips((d.seal_appendix || {}).missing_sides || [], (d.seal_appendix || {}).present_sides || []) +
        ' <a href="/movements.html" style="color:var(--accent)">去机芯入台交班 →</a> ' +
        '<a href="/seals.html" style="color:var(--accent)">封印附页 →</a></div></div>';
    }
  }

  function bind() {
    WH.wireChrome();
    $("btn-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));
    $("btn-bal-ho-query").onclick = () => queryTrace().catch((e) => {
      $("bal-ho-trace").innerHTML = '<div class="ho-reason">查询失败：' + WH.esc(e.message) + "</div>";
      WH.flash(e, true);
    });
    $("bal-ho-ref").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); $("btn-bal-ho-query").click(); }
    });
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await WH.post(api, body);
        WH.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { WH.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await WH.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        WH.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { WH.flash(ex, true); }
    };
  }

  function start() {
    bind();
    setTimeout(async () => {
      try { await WH.boot(title); await refresh(); }
      catch (e) { WH.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

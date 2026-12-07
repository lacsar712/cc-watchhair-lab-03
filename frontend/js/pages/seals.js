/* 钟表游丝校准台 · 工位封印交接条附页 */
(function () {
  const title = "工位封印附页";
  const $ = (id) => document.getElementById(id);
  let currentRef = "";

  function statTiles(stats) {
    if (!stats) return "";
    const items = [
      ["主行号牌", stats.movement_plates],
      ["封印行", stats.station_seal_rows],
      ["交接条(正式)", stats.formal_slip_rows],
      ["凭证 formal/intent/archived", stats.voucher_formal + "/" + stats.voucher_intent + "/" + stats.voucher_archived],
      ["账册 committed/rejected", stats.attempt_committed + "/" + stats.attempt_rejected],
      ["已交班集合", stats.handed_plates],
      ["归档行", stats.archive_rows],
    ];
    return items.map(([k, v]) => '<div class="ho-stat"><b>' + WH.esc(v) + "</b>" + WH.esc(k) + "</div>").join("");
  }

  function renderAppendix(appendix) {
    const el = $("seal-appendix");
    const plates = appendix.plates || [];
    if (!plates.length) { el.innerHTML = '<p class="muted">暂无封印/号牌记录。</p>'; return; }
    el.innerHTML = plates.map((p) => {
      const sealRows = (p.seals || []).length
        ? '<table><thead><tr><th>侧别</th><th>封印号</th><th>封印码</th><th>凭证</th><th>状态</th><th>时间</th></tr></thead><tbody>' +
          p.seals.map((s) => "<tr><td>" + WH.esc(s.side_label || s.side) + "</td><td>" + WH.esc(s.seal_no) +
            "</td><td>" + WH.esc(s.seal_code || "") + "</td><td>" + WH.esc(s.voucher_no || "") +
            "</td><td>" + WH.esc(s.state) + "</td><td>" + WH.esc(s.created_at || "") + "</td></tr>").join("") +
          "</tbody></table>"
        : '<p class="muted">已落封印行 0（整笔回滚零行）。</p>';
      const reason = p.latest_reason
        ? '<div class="ho-reason" style="margin:6px 0">最近账册 ' + WH.esc(p.latest_attempt_result || "") +
          "：" + WH.esc(p.latest_reason) +
          ' <span class="muted">（缺侧来源：' + WH.esc(p.missing_source) + "）</span></div>"
        : '<p class="muted" style="margin:6px 0">无交班尝试记录。</p>';
      return '<div class="ho-plate-card" style="margin:10px 0;display:block">' +
        "<h4><span>" + WH.esc(p.move_no) + '</span><span class="chip ' + (p.complete ? "ok" : "warn") + '">' +
          (p.complete ? "双侧封印齐" : "缺侧：" + WH.esc((p.missing_labels || []).join("、") || "双侧")) + "</span></h4>" +
        "<div>" + WH.sideChips(p.missing_sides, p.present_sides) +
          (p.formal_voucher_no ? ' <span class="chip ok">正式凭证 ' + WH.esc(p.formal_voucher_no) + "</span>" : "") +
        "</div>" + reason + sealRows + "</div>";
    }).join("");
  }

  function renderReconcile(rec) {
    const el = $("reconcile-box");
    $("seal-stats").innerHTML = statTiles(rec.stats);
    $("appx-checked").textContent = "核对时间 " + (rec.checked_at || "");
    const rows = (rec.plates || []).map((p) =>
      "<tr><td><b>" + WH.esc(p.move_no) + "</b></td>" +
      "<td>" + (p.main ? "有" : '<span class="chip warn">无主行</span>') + "</td>" +
      "<td>" + p.seal_rows + "</td><td>" + p.formal_slip_rows + "</td>" +
      "<td>" + WH.sideChips(p.missing_sides, []) + "</td>" +
      "<td>" + WH.esc(p.voucher_state || "无凭证") + "</td>" +
      '<td>' + (p.consistent ? '<span class="chip ok">相符</span>' : '<span class="chip warn">不符</span>') +
        (p.issues && p.issues.length ? "<div class='pc-detail'>" + p.issues.map(WH.esc).join("；") + "</div>" : "") +
      "</td></tr>").join("");
    el.innerHTML =
      '<div class="row" style="margin-bottom:8px">' +
      '<span class="chip ' + (rec.mismatch_count === 0 ? "ok" : "warn") + '">mismatch_count=' + rec.mismatch_count + "</span>" +
      '<span class="chip">孤儿交接条 ' + rec.orphan_slips + "</span>" +
      '<span class="chip">孤儿封印 ' + rec.orphan_seals + "</span>" +
      "</div>" +
      "<table><thead><tr><th>号牌</th><th>主行</th><th>封印行</th><th>正式条</th><th>左右侧</th><th>凭证态</th><th>账实</th></tr></thead><tbody>" +
      rows + "</tbody></table>";
  }

  async function loadAll(ref) {
    currentRef = ref || "";
    const qs = currentRef ? "?move_no=" + encodeURIComponent(currentRef) : "";
    const [appx, recResp, board] = await Promise.all([
      WH.get("/api/movements/seals" + qs),
      WH.get("/api/movements/reconcile"),
      WH.get("/api/gate/handover" + (currentRef ? "?ref=" + encodeURIComponent(currentRef) : "")),
    ]);
    renderAppendix(appx.appendix);
    renderReconcile(recResp.reconcile);
    WH.renderHoLamps($("seal-lamps"), board.lamps);
  }

  async function loadArchive() {
    const box = $("archive-box");
    try {
      const data = await WH.get("/api/movements/archive?limit=100");
      const items = data.items || [];
      if (!items.length) { box.innerHTML = '<p class="muted">归档层为空：尚无残交班被沉入。</p>'; return; }
      box.innerHTML = "<table><thead><tr><th>归档时间</th><th>凭证</th><th>号牌</th><th>交接条</th><th>原因</th><th>操作人</th></tr></thead><tbody>" +
        items.map((a) => "<tr><td>" + WH.esc(a.archived_at) + "</td><td>" + WH.esc(a.voucher_no) +
          "</td><td>" + WH.esc(a.move_no) + "</td><td>" + WH.esc(a.slip_no || "") +
          "</td><td>" + WH.esc(a.reason || "") + "</td><td>" + WH.esc(a.actor || "") + "</td></tr>").join("") +
        "</tbody></table>";
    } catch (e) {
      box.innerHTML = '<p class="muted">归档层读取失败：' + WH.esc(e.message) + "</p>";
    }
  }

  function bind() {
    WH.wireChrome();
    $("btn-seal-query").onclick = () => {
      const ref = $("seal-ref").value.trim();
      loadAll(ref).catch((e) => WH.flash(e, true));
    };
    $("btn-seal-all").onclick = () => {
      $("seal-ref").value = "";
      loadAll("").catch((e) => WH.flash(e, true));
    };
    const reload = () => loadAll($("seal-ref").value.trim()).catch((e) => WH.flash(e, true));
    $("btn-reconcile").onclick = reload;
    $("btn-rec-refresh").onclick = reload;
    $("btn-archive-refresh").onclick = () => loadArchive().catch((e) => WH.flash(e, true));
    $("seal-ref").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); $("btn-seal-query").click(); }
    });
  }

  function start() {
    bind();
    setTimeout(async () => {
      try {
        await WH.boot(title);
        await loadAll("");
        await loadArchive();
      } catch (e) { WH.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

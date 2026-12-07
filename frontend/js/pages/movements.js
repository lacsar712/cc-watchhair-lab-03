/* 钟表游丝校准台 · 机芯入台（含拉绍德封交班控制台） */
(function () {
  const api = "/api/movements";
  const title = "机芯入台";
  const ho = { moveNo: "", detail: null };
  const $ = (id) => document.getElementById(id);

  async function refresh() {
    const rows = await WH.get(api);
    WH.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "move_no", "status", "handover_state", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  /* ================= 拉绍德封交班控制台 ================= */

  function bundleFromForm() {
    const moveNo = $("ho-move-no").value.trim();
    const left = $("ho-seal-l").value.trim();
    const right = $("ho-seal-r").value.trim();
    const slipNo = $("ho-slip-no").value.trim();
    const shift = $("ho-shift").value.trim();
    const note = $("ho-note").value.trim();
    const seals = [];
    if (left) seals.push({ side: "left", seal_no: left });
    if (right) seals.push({ side: "right", seal_no: right });
    const slip = {};
    if (slipNo) slip.slip_no = slipNo;
    if (shift) slip.shift = shift;
    if (note) slip.note = note;
    return { move_no: moveNo, seals, slip };
  }

  function renderBadge(d) {
    const badge = $("ho-badge");
    badge.className = "ho-badge " + (d.badge.lit ? "lit" : "off");
    $("ho-badge-label").textContent = d.badge.label;
  }

  function renderReasonAndOk(d) {
    const reasonBox = $("ho-reason");
    if (d.rejection) {
      reasonBox.className = "ho-reason";
      reasonBox.innerHTML =
        "<b>拒因钉在入台详情：</b>" + WH.esc(d.rejection.reason) +
        '<div class="muted" style="margin-top:4px">账册 ' + WH.esc(d.rejection.attempt_no || "") +
        " · 操作 " + WH.esc(d.rejection.actor || "") +
        " · " + WH.esc(d.rejection.created_at || "") + "</div>";
    } else {
      reasonBox.className = "hidden";
      reasonBox.innerHTML = "";
    }
    const okBox = $("ho-okbox");
    if (d.badge.lit && d.voucher) {
      okBox.className = "ho-okbox";
      okBox.innerHTML =
        "<b>正式徽亮 · 交班计数已涨：</b>凭证 " + WH.esc(d.voucher.voucher_no) +
        "；工位封印 " + d.counts.seal_rows + " 行（左右双侧）；正式交接条 " +
        d.counts.formal_slip_rows + " 条。游丝选配已可读此号牌。";
    } else {
      okBox.className = "hidden";
      okBox.innerHTML = "";
    }
  }

  function sealsTable(seals) {
    if (!seals.length) return '<p class="muted">封印零行：缺件整笔回滚后 station_seal 不落任何行。</p>';
    return '<table><thead><tr><th>侧别</th><th>封印号</th><th>封印码</th><th>所属凭证</th><th>状态</th><th>落印时间</th></tr></thead><tbody>' +
      seals.map((s) => "<tr><td>" + WH.esc(s.side_label || s.side) + "</td><td>" + WH.esc(s.seal_no) +
        "</td><td>" + WH.esc(s.seal_code || "") + "</td><td>" + WH.esc(s.voucher_no || "") +
        "</td><td>" + WH.esc(s.state) + "</td><td>" + WH.esc(s.created_at || "") + "</td></tr>").join("") +
      "</tbody></table>";
  }

  function slipsTable(slips) {
    if (!slips.length) return '<p class="muted">交接条零行（计数以 formal 行为准，回滚后不涨）。</p>';
    return '<table><thead><tr><th>交接条号</th><th>班次</th><th>状态</th><th>所属凭证</th><th>备注</th><th>创建时间</th></tr></thead><tbody>' +
      slips.map((s) => "<tr><td>" + WH.esc(s.slip_no) + "</td><td>" + WH.esc(s.shift || "") +
        "</td><td><span class='chip " + (s.state === "formal" ? "ok" : "warn") + "'>" + WH.esc(s.state) +
        "</span></td><td>" + WH.esc(s.voucher_no || "") + "</td><td>" + WH.esc(s.note || "") +
        "</td><td>" + WH.esc(s.created_at || "") + "</td></tr>").join("") + "</tbody></table>";
  }

  function renderDetail(d) {
    const appx = d.seal_appendix || {};
    const attemptsHtml = d.attempts.length
      ? '<ul class="ho-attempts" style="list-style:none;padding-left:0;margin:0">' +
        d.attempts.map((a) => {
          const cls = a.result === "committed" || a.result === "promoted" ? "ok"
            : (a.result === "rejected" ? "warn" : "");
          return "<li style='padding:3px 0;border-bottom:1px solid var(--line)'>[" + WH.esc(a.created_at) +
            '] <span class="chip ' + cls + '">' + WH.esc(a.result) + "</span> " + WH.esc(a.attempt_no) +
            (a.reason ? " — " + WH.esc(a.reason) : "") + "</li>";
        }).join("") + "</ul>"
      : '<p class="muted">暂无交班账册尝试。</p>';
    $("ho-detail").innerHTML =
      '<div class="ho-sub">主行 / 凭证 / 计数</div>' +
      '<div class="kv">' +
      "<div><b>主行</b>" + (d.movement
        ? WH.esc(d.movement.status) + " · 交班态 " + WH.esc(d.movement.handover_state || "未交班")
        : '<span class="chip warn">无主行（请先在下方“本工序写入”建主行）</span>') + "</div>" +
      "<div><b>凭证</b>" + (d.voucher
        ? WH.esc(d.voucher.voucher_no) + "（" + WH.esc(d.voucher.state) + " / " + WH.esc(d.voucher.completeness) + "）"
        : "无凭证") + "</div>" +
      "<div><b>计数</b>封印 " + d.counts.seal_rows + " 行 · 交接条 " + d.counts.slip_rows +
        "（正式 " + d.counts.formal_slip_rows + "）· 账册 " + d.counts.attempts + " 条</div>" +
      "<div><b>封印侧别</b>" + WH.sideChips(appx.missing_sides || [], appx.present_sides || []) + "</div>" +
      "</div>" +
      '<div class="ho-sub">工位封印 station_seal</div>' + sealsTable(d.seals) +
      '<div class="ho-sub">交接条 handover_slip</div>' + slipsTable(d.slips) +
      '<div class="ho-sub">交班审计账册 handover_attempt（最近 20 条）</div>' + attemptsHtml;
  }

  async function loadDetail(mn) {
    mn = (mn || $("ho-move-no").value.trim()).trim();
    if (!mn) { WH.flash("请先输入交班号牌", true); return; }
    $("ho-move-no").value = mn;
    ho.moveNo = mn;
    const [dresp, board] = await Promise.all([
      WH.get("/api/movements/handover?move_no=" + encodeURIComponent(mn)),
      WH.get("/api/gate/handover?ref=" + encodeURIComponent(mn)),
    ]);
    ho.detail = dresp.detail;
    renderBadge(ho.detail);
    renderReasonAndOk(ho.detail);
    renderDetail(ho.detail);
    WH.renderHoLamps($("ho-lamps"), board.lamps);
    $("ho-voucher-line").textContent = ho.detail.voucher
      ? "凭证 " + ho.detail.voucher.voucher_no + " · " + ho.detail.voucher.state
      : "尚无凭证";
    $("ho-counts-line").textContent =
      "封印 " + ho.detail.counts.seal_rows + " / 正式条 " + ho.detail.counts.formal_slip_rows;
  }

  async function loadAllBoard() {
    const board = await WH.get("/api/gate/handover");
    WH.renderHoLamps($("ho-lamps"), board.lamps);
    const cards = board.plates.map((p) =>
      '<div class="ho-plate-card"><h4><span>' + WH.esc(p.move_no) +
      '</span><span class="chip ' + (p.ok ? "ok" : "warn") + '">' + (p.ok ? "齐套" : "未齐") + "</span></h4>" +
      WH.sideChips(p.missing_sides, p.present_sides) +
      '<div class="pc-detail">' + WH.esc(p.detail) + "</div></div>").join("");
    $("ho-detail").innerHTML =
      '<div class="ho-sub">全部号牌交班灯板（' + board.plates.length + " 个号牌；点击号牌可载入详情）</div>" +
      '<div class="ho-plate-cards">' + (cards || '<p class="muted">尚无号牌</p>') + "</div>";
    $("ho-badge").className = "ho-badge " + (board.all_green ? "lit" : "off");
    $("ho-badge-label").textContent = board.all_green
      ? "全部号牌正式已交班"
      : "有未齐套号牌（已交班 " + board.stats.handed_plates + " / 主行 " + board.stats.movement_plates + "）";
    $("ho-reason").className = "hidden";
    $("ho-reason").innerHTML = "";
    $("ho-okbox").className = "hidden";
    $("ho-okbox").innerHTML = "";
    $("ho-voucher-line").textContent = "";
    $("ho-counts-line").textContent =
      "封印行 " + board.stats.station_seal_rows + " · 正式条 " + board.stats.formal_slip_rows +
      " · 账册 committed/rejected=" + board.stats.attempt_committed + "/" + board.stats.attempt_rejected;
    ho.detail = null;
    ho.moveNo = "";
    // 点卡片载入该号牌
    $("ho-detail").querySelectorAll(".ho-plate-card h4 span:first-child").forEach((sp) => {
      sp.style.cursor = "pointer";
      sp.title = "点击载入该号牌";
      sp.onclick = () => loadDetail(sp.textContent.trim()).catch((e) => WH.flash(e, true));
    });
  }

  function bindHo() {
    $("ho-load").onclick = () => loadDetail().catch((e) => WH.flash(e, true));
    $("ho-load-all").onclick = () => loadAllBoard().catch((e) => WH.flash(e, true));
    $("ho-move-no").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); loadDetail().catch((err) => WH.flash(err, true)); }
    });

    $("ho-submit").onclick = async () => {
      const body = bundleFromForm();
      if (!body.move_no) { WH.flash("请填写交班号牌", true); return; }
      try {
        const out = await WH.post("/api/movements/handover", body);
        WH.flash("交班写口成功：" + (out.message || "已一次写齐"), false);
        await refresh();
        await loadDetail(body.move_no);
      } catch (e) {
        WH.flash("交班被拒 · 整笔回滚计数不涨：" + e.message, true);
        await loadDetail(body.move_no).catch(() => {});
      }
    };

    $("ho-intent").onclick = async () => {
      const body = bundleFromForm();
      if (!body.move_no) { WH.flash("请填写交班号牌", true); return; }
      try {
        const out = await WH.post("/api/movements/handover/intent", body);
        WH.flash(
          "意图已入账册并物化凭证 " + (out.voucher && out.voucher.voucher_no) +
          (out.complete ? "（件齐，可点③升正）" : "（残件：" + (out.reason || "缺件") + "，可④归档）"),
          false
        );
        await loadDetail(body.move_no);
      } catch (e) {
        WH.flash("意图登记失败：" + e.message, true);
        await loadDetail(body.move_no).catch(() => {});
      }
    };

    $("ho-promote").onclick = async () => {
      const vno = ho.detail && ho.detail.voucher ? ho.detail.voucher.voucher_no : "";
      if (!vno) { WH.flash("请先“载入交班详情”拿到意图凭证号", true); return; }
      try {
        const out = await WH.post("/api/movements/handover/promote", { voucher_no: vno });
        WH.flash("升正成功：" + (out.message || vno), false);
        await refresh();
        await loadDetail(ho.moveNo);
      } catch (e) {
        WH.flash("升正被拒：" + e.message, true);
        await loadDetail(ho.moveNo).catch(() => {});
      }
    };

    $("ho-archive").onclick = async () => {
      const vno = ho.detail && ho.detail.voucher && ho.detail.voucher.state === "intent"
        ? ho.detail.voucher.voucher_no : "";
      const mn = ho.moveNo || $("ho-move-no").value.trim();
      if (!vno && !mn) { WH.flash("请先载入要归档的残交班号牌/凭证", true); return; }
      try {
        const out = await WH.post("/api/movements/handover/archive", { voucher_no: vno, move_no: mn });
        WH.flash("残交班已沉入只读归档层 " + (out.count || 0) + " 份：" + (out.archived || []).join(", "), false);
        if (mn) await loadDetail(mn);
      } catch (e) { WH.flash("归档失败：" + e.message, true); }
    };
  }

  /* ================= 原有台账 / 表单 / 联读 ================= */

  function bind() {
    WH.wireChrome();
    bindHo();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await WH.post(api, body);
        WH.flash(title + "已写入", false);
        e.target.reset();
        if (body.move_no) {
          $("ho-move-no").value = body.move_no;
          await loadDetail(body.move_no).catch(() => {});
        }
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
      try {
        await WH.boot(title);
        await refresh();
        await loadAllBoard();
      } catch (e) { WH.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

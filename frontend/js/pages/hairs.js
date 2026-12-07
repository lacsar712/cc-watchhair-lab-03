/* 钟表游丝校准台 · 游丝选配（含已交班可选配集合） */
(function () {
  const api = "/api/hairs";
  const title = "游丝选配";
  const $ = (id) => document.getElementById(id);

  async function refresh() {
    const rows = await WH.get(api);
    WH.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "hair_no", "move_no", "spring_code", "status", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  /* ===== 交班读集合：残交班/只有主行不得刷成可选配 ===== */
  async function loadSelectable() {
    const data = await WH.get("/api/hairs/selectable");
    const items = data.items || [];
    const handed = data.handed || [];
    const lampEl = $("hairs-lamp");
    const ref = (document.querySelector('#action-form [name="move_no"]') || {}).value || "";
    const lamp = await WH.get("/api/gate/handover" + (ref ? "?ref=" + encodeURIComponent(ref.trim()) : ""));
    WH.renderHoLamps(lampEl, lamp.lamps);

    const box = $("selectable-box");
    if (!items.length) {
      box.innerHTML =
        '<div class="ho-reason"><b>游丝选配读交班空：</b>当前没有任何号牌完成合格交班' +
        "（主行 + 工位左右封印 + 交接条一次写齐并升正）。未交班/残交班不会出现在此，" +
        '请到 <a href="/movements.html" style="color:var(--accent)">机芯入台 · 拉绍德封交班写口</a> 处理。</div>';
      return;
    }
    box.innerHTML =
      '<div class="ho-stat-tiles"><div class="ho-stat"><b>' + items.length + '</b>可选配机芯</div>' +
      '<div class="ho-stat"><b>' + handed.length + '</b>已交班集合号牌</div></div>' +
      '<div class="ho-plate-cards">' + items.map((m) => {
        const h = m.handover || {};
        return '<div class="ho-plate-card"><h4><span>' + WH.esc(m.move_no) +
          '</span><span class="chip ok">已交班</span></h4>' +
          '<div class="pc-detail">口径 ' + WH.esc(m.caliber || "") + " · 数量 " + WH.esc(m.qty ?? "") +
          " · 主行态 " + WH.esc(m.status || "") + "</div>" +
          '<div class="pc-detail">凭证 ' + WH.esc(h.voucher_no || "") + "<br/>交接条 " +
          WH.esc(h.slip_no || "") + " · 班次 " + WH.esc(h.shift || "") +
          (h.promoted_at ? " · 升正 " + WH.esc(h.promoted_at) : "") + "</div>" +
          '<div class="ho-link-row"><button type="button" class="secondary" data-pick-move="' +
          WH.esc(m.move_no) + '">填入选配表单 move_no</button></div></div>';
      }).join("") + "</div>";
    box.querySelectorAll("[data-pick-move]").forEach((btn) => {
      btn.onclick = () => {
        const input = document.querySelector('#action-form [name="move_no"]');
        if (input) { input.value = btn.dataset.pickMove; input.focus(); }
        WH.flash("已填入号牌 " + btn.dataset.pickMove + "，可继续填写游丝信息", false);
      };
    });
  }

  function bind() {
    WH.wireChrome();
    $("btn-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));
    $("btn-selectable-refresh").onclick = () => loadSelectable().catch((e) => WH.flash(e, true));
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
        await loadSelectable();
      } catch (ex) {
        // 未交班号牌写口同拒：后端 400 文案含“交班”，直接钉在 flash
        WH.flash(ex, true);
      }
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
        await loadSelectable();
      } catch (e) { WH.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

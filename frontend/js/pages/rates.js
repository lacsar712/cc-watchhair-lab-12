/* 钟表游丝校准台 · 走时走字（改日差：甲路直写 / 乙路切流账册） */
(function () {
  const api = "/api/rates";
  const title = "走时走字";
  async function refresh() {
    const rows = await WH.get(api);
    WH.renderTable(document.getElementById("data-table"), rows.items || [],
      ["id", "rate_no", "bal_no", "spd_s", "status", "target_badge", "drift_rejects", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    renderRejects(rows.items || []);
  }
  function renderRejects(items) {
    const box = document.getElementById("drift-reject-box");
    if (!box) return;
    const lines = [];
    items.forEach((r) => {
      (r.drift_rejects || []).forEach((msg) => lines.push(r.rate_no + "｜拒因：" + msg));
    });
    box.innerHTML = lines.length
      ? lines.map((m) => '<p class="chip warn">' + m + "</p>").join("")
      : '<span class="chip ok">无改日差拒因</span>';
  }
  function driftBody(form) {
    const fd = new FormData(form);
    const body = {};
    fd.forEach((v, k) => { body[k] = v; });
    body.refresh_refs = !!fd.get("refresh_refs");
    return body;
  }
  function bind() {
    WH.wireChrome();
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
        await refresh();
      } catch (ex) { WH.flash(ex, true); }
    };
    const driftForm = document.getElementById("drift-form");
    document.getElementById("btn-drift-alpha").onclick = async () => {
      try {
        const out = await WH.post(api + "/drift", driftBody(driftForm));
        WH.flash("甲路改日差已同事务双写：" + JSON.stringify(out.ledger || {}), false);
        driftForm.reset();
        await refresh();
      } catch (ex) {
        WH.flash("改日差被拒（正式目标不动）：" + ex.message, true);
        await refresh().catch(() => {});
      }
    };
    document.getElementById("btn-drift-stage").onclick = async () => {
      try {
        const body = driftBody(driftForm);
        delete body.refresh_refs;
        const out = await WH.post(api + "/drift/stage", body);
        WH.flash("已沉切流账册（staged，正式侧零写入），批号=" + (out.item && out.item.batch_no), false);
        driftForm.reset();
        await refresh();
      } catch (ex) {
        WH.flash("沉切被拒：" + ex.message, true);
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
      try { await WH.boot(title); await refresh(); }
      catch (e) { WH.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

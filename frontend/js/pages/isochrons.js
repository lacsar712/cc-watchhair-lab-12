/* 钟表游丝校准台 · 等时性测 */
(function () {
  const api = "/api/isochrons";
  const title = "等时性测";
  async function refresh() {
    const rows = await WH.get(api);
    const items = (rows.items || []).map((r) => Object.assign({}, r, {
      ref_state: r.ref_fresh === 1 ? "已刷" : "未刷",
      stale_flag: r.stale ? "引用停旧" : "齐套"
    }));
    WH.renderTable(document.getElementById("data-table"), items,
      ["id", "iso_no", "bal_no", "delta_s", "status", "rate_ref_no", "ref_spd_s", "ref_state", "stale_flag", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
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

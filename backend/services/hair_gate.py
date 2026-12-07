# -*- coding: utf-8 -*-
"""联读门闩 · 钟表游丝校准台。

改日差门闩：走字目标（rate_run.spd_s）与等时引用（isochron_test.ref_*）必须齐套；
未刷引用不得刷成齐套，staged 切流包不得伪装升正，检定签无假新目标徽。
"""
from __future__ import annotations
from typing import Any
from db import connect


def _drift_rows(conn):
    """走字目标 ↔ 等时引用 联查（跨表双写核对账实）。"""
    return conn.execute(
        """SELECT r.id AS rate_id, r.rate_no, r.bal_no, r.spd_s AS live_spd, r.row_ver,
                  i.id AS iso_id, i.iso_no, i.rate_ref_id, i.rate_ref_no,
                  i.ref_spd_s, i.ref_fresh
           FROM rate_run r
           LEFT JOIN isochron_test i ON i.bal_no = r.bal_no
           ORDER BY r.id, i.id"""
    ).fetchall()


def _rate_fresh_map(conn) -> dict[str, bool]:
    """每个 rate_no 是否所有等时引用都与现行目标齐套。"""
    fresh: dict[str, bool] = {}
    for r in _drift_rows(conn):
        d = dict(r)
        ok = (
            d["rate_ref_id"] == d["rate_id"]
            and d["rate_ref_no"] == d["rate_no"]
            and d["ref_fresh"] == 1
            and d["ref_spd_s"] is not None
            and float(d["ref_spd_s"]) == float(d["live_spd"])
        )
        fresh[d["rate_no"]] = fresh.get(d["rate_no"], True) and ok and d["iso_id"] is not None
    return fresh


def drift_readiness() -> dict[str, Any]:
    """检定闸日差引用齐套自查（三红之检定闸）。半修态必须红。"""
    items: list[str] = []
    with connect() as conn:
        for r in _drift_rows(conn):
            d = dict(r)
            if d["iso_id"] is None:
                items.append(f"检定闸·{d['rate_no']} 缺等时册，改日差无引用可刷，门闩红")
                continue
            if d["rate_ref_id"] != d["rate_id"] or d["rate_ref_no"] != d["rate_no"]:
                items.append(f"检定闸·{d['rate_no']} 等时 {d['iso_no']} 未挂本走字目标")
            elif d["ref_fresh"] != 1:
                items.append(f"检定闸·{d['rate_no']} 等时引用未刷新（ref_fresh=0）")
            elif float(d["ref_spd_s"]) != float(d["live_spd"]):
                items.append(
                    f"检定闸·{d['rate_no']} 引用停旧 {d['ref_spd_s']} ≠ 走字现行 {d['live_spd']}"
                )
        staged = conn.execute(
            "SELECT batch_no, rate_no FROM drift_ledger WHERE state='staged'"
        ).fetchall()
    for s in staged:
        sd = dict(s)
        items.append(f"检定闸·切流包 {sd['batch_no']}（{sd['rate_no']}）仍 staged，未升正不得齐套")
    return {"module": "hair_gate", "ok": not items, "items": items}


def drift_pack(batch_no: str) -> dict[str, Any]:
    """账册物化包视图：staged 包 formal_written 必须为 0。"""
    with connect() as conn:
        led = conn.execute(
            "SELECT * FROM drift_ledger WHERE batch_no=? ORDER BY id DESC LIMIT 1",
            (batch_no,),
        ).fetchone()
        if led is None:
            return {"batch_no": batch_no, "state": "missing", "formal_written": 0}
        d = dict(led)
        d["formal_written"] = 1 if d["state"] == "promoted" and d["refresh_done"] == 1 else 0
        return d


def _badge_map(conn) -> dict[str, str]:
    """新目标徽：只有引用齐套（已升正并同事务刷新）的走字目标才挂。"""
    return {rate_no: ("新目标" if ok else "引用待刷") for rate_no, ok in _rate_fresh_map(conn).items()}


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
            "movements": conn.execute("SELECT * FROM movement_in ORDER BY id DESC LIMIT 8").fetchall(),
            "hairs": conn.execute("SELECT * FROM hairspring_pick ORDER BY id DESC LIMIT 8").fetchall(),
            "balances": conn.execute("SELECT * FROM balance_fit ORDER BY id DESC LIMIT 8").fetchall(),
            "isochrons": conn.execute("SELECT * FROM isochron_test ORDER BY id DESC LIMIT 8").fetchall(),
            "positions": conn.execute("SELECT * FROM position_test ORDER BY id DESC LIMIT 8").fetchall(),
            "temps": conn.execute("SELECT * FROM temp_comp ORDER BY id DESC LIMIT 8").fetchall(),
            "rates": conn.execute("SELECT * FROM rate_run ORDER BY id DESC LIMIT 8").fetchall(),
            "certs": conn.execute("SELECT * FROM final_cert ORDER BY id DESC LIMIT 8").fetchall(),
        }
        badges = _badge_map(conn)
        iso_live = {
            dict(r)["id"]: dict(r)
            for r in conn.execute(
                """SELECT i.id, r.rate_no AS live_rate_no, r.spd_s AS live_spd_s
                   FROM isochron_test i LEFT JOIN rate_run r ON r.id=i.rate_ref_id"""
            ).fetchall()
        }
        staged_batches = [
            dict(r)["batch_no"]
            for r in conn.execute("SELECT batch_no FROM drift_ledger WHERE state='staged'").fetchall()
        ]
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    # 走字席与检定签共享同一套诚实徽：半修态绝不挂假新目标徽
    for row in out["rates"]:
        row["target_badge"] = badges.get(row["rate_no"], "引用待刷")
    for row in out["certs"]:
        row["target_badge"] = badges.get(row["rate_no"], "引用待刷")
    for row in out["isochrons"]:
        lv = iso_live.get(row["id"], {})
        row["stale"] = not (
            row.get("ref_fresh") == 1
            and row.get("ref_spd_s") is not None
            and lv.get("live_spd_s") is not None
            and float(row["ref_spd_s"]) == float(lv["live_spd_s"])
            and row.get("rate_ref_no") == lv.get("live_rate_no")
        )

    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    drift = drift_readiness()
    checks.append({
        "title": "drift-ref-rates",
        "ok": drift["ok"],
        "detail": "走字目标↔等时引用齐套" if drift["ok"] else "；".join(drift["items"][:4]),
    })
    checks.append({
        "title": "drift-ref-isochrons",
        "ok": drift["ok"],
        "detail": "等时引用均已同事务刷新" if drift["ok"] else "等时引用存在停旧/未刷",
    })
    checks.append({
        "title": "drift-ref-gate",
        "ok": drift["ok"] and not staged_batches,
        "detail": "检定闸日差门闩齐套" if drift["ok"] and not staged_batches
        else f"未升正切流包 {len(staged_batches)} 个或引用未齐",
    })
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "staged_batches": staged_batches,
        "readiness": {
            "summary_zh": "联读齐套概览（含改日差跨表引用门闩）",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册" if c["title"] not in {
                "drift-ref-rates", "drift-ref-isochrons", "drift-ref-gate"} else "日差门闩",
                "ref": c["title"], "text": c["detail"]})
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '钟表游丝校准台', "triage": t, "chain": '机芯入台 → 游丝选配 → 摆轮装校 → 等时性测 → 位差测 → 温度补偿 → 走时走字 → 出厂检定签', "rules": rules_bundle()}

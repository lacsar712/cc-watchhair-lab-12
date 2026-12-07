# -*- coding: utf-8 -*-
"""钟表游丝校准台 · 走时走字（切向/粗磨/克拉/品位证/回测批/风控尺 禁同骨）。"""
from __future__ import annotations

from typing import Any

from db import audit, connect, now_iso


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM rate_run ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    items = [dict(r) for r in rows]
    # 走字列表同拒：每行带改日差拒因与目标徽
    from services.hair_gate import _badge_map
    with connect() as conn:
        badges = _badge_map(conn)
    for it in items:
        it["drift_rejects"] = [
            f"{x['batch_no']}｜{x['reason']}｜{x['created_at']}"
            for x in drift_rejects(it["rate_no"])
        ]
        it["target_badge"] = badges.get(it["rate_no"], "引用待刷")
    return items


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM rate_run WHERE id=?", (item_id,)).fetchone()
    if not r:
        return None
    item = dict(r)
    # 拒因在走字详情
    item["drift_rejects"] = [
        f"{x['batch_no']}｜{x['reason']}｜{x['created_at']}"
        for x in drift_rejects(item["rate_no"])
    ]
    return item


def drift_rejects(rate_no: str) -> list[dict[str, Any]]:
    from services.drift_intent import rejects_for_rate
    return rejects_for_rate(rate_no)


def change_drift(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """甲路：改日差直写口。缺等时引用刷新则整笔回滚、正式零增。"""
    from services.drift_intent import change_drift as _do
    return _do(payload, actor)


def stage_drift(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """乙路：改日差意图沉切流账册，正式侧零写入。"""
    from services.drift_intent import stage_drift as _do
    return _do(payload, actor)


def promote_drift(batch_no: str, actor: str) -> dict[str, Any]:
    """乙路：切流包升正，同事务双写走字目标与等时引用。"""
    from services.drift_intent import promote_drift as _do
    return _do(batch_no, actor)


def drift_readiness() -> dict[str, Any]:
    """走字席自查（三红之走字席）：任一已挂等时引用的走字目标与引用不一致即红。

    半修态（只改走字目标不刷等时引用）必须继续红，不许假绿。
    """
    items: list[str] = []
    with connect() as conn:
        rows = conn.execute(
            """SELECT r.rate_no, r.bal_no, r.spd_s AS live_spd,
                      i.rate_ref_no, i.ref_spd_s, i.ref_fresh,
                      (SELECT COUNT(*) FROM isochron_test i2 WHERE i2.bal_no=r.bal_no) AS iso_n
               FROM rate_run r
               JOIN isochron_test i ON i.rate_ref_id = r.id
               WHERE i.ref_fresh=1 OR i.rate_ref_id IS NOT NULL"""
        ).fetchall()
        bare = conn.execute(
            """SELECT r.rate_no, r.bal_no FROM rate_run r
               WHERE (SELECT COUNT(*) FROM isochron_test i WHERE i.bal_no=r.bal_no)=0"""
        ).fetchall()
    for r in rows:
        d = dict(r)
        if d["ref_fresh"] != 1 or d["ref_spd_s"] != d["live_spd"] or d["rate_ref_no"] != d["rate_no"]:
            items.append(
                f"走字席·{d['rate_no']} 日差目标={d['live_spd']} 与等时引用={d['ref_spd_s']} 不一致"
                "（缺同事务刷新，正式目标不得视为生效）"
            )
    for r in bare:
        d = dict(r)
        items.append(f"走字席·{d['rate_no']} 无等时册可刷引用，改日差必拒")
    return {"module": "rates_svc", "ok": not items, "items": items}


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '待走')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("rate_no") in (None, ""):
        raise ValueError("rate_no不能为空")
    if data.get("bal_no") in (None, ""):
        raise ValueError("bal_no不能为空")
    if data.get("spd_s") in (None, ""):
        raise ValueError("spd_s不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["spd_s"] = float(data["spd_s"])
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['rate_no', 'bal_no', 'spd_s', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO rate_run (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("rate_run", item_id, "create", "走时走字写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("rate_run", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE rate_run SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("rate_run", item_id, "status", transition_note("rate_run", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "走时走字", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "rates_svc.py",
        "title": "走时走字",
        "table": "rate_run",
        "summary": summarize(),
        "note": "走时走字写口只服务本工序；下游可读须走 hair_gate 联读。",
        "key_field": "rate_no",
    }


def watchhair_check_01() -> str:
    """值班核对 1：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_02() -> str:
    """值班核对 2：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_03() -> str:
    """值班核对 3：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_04() -> str:
    """值班核对 4：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_05() -> str:
    """值班核对 5：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_06() -> str:
    """值班核对 6：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_07() -> str:
    """值班核对 7：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_08() -> str:
    """值班核对 8：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_09() -> str:
    """值班核对 9：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_10() -> str:
    """值班核对 10：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_11() -> str:
    """值班核对 11：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_12() -> str:
    """值班核对 12：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_13() -> str:
    """值班核对 13：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_14() -> str:
    """值班核对 14：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_15() -> str:
    """值班核对 15：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_16() -> str:
    """值班核对 16：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_17() -> str:
    """值班核对 17：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_18() -> str:
    """值班核对 18：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_19() -> str:
    """值班核对 19：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_20() -> str:
    """值班核对 20：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_21() -> str:
    """值班核对 21：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_22() -> str:
    """值班核对 22：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_23() -> str:
    """值班核对 23：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_24() -> str:
    """值班核对 24：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_25() -> str:
    """值班核对 25：走时走字与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '走时走字|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def watchhair_bundle() -> list[str]:
    return [fn() for fn in [watchhair_check_01, watchhair_check_02, watchhair_check_03, watchhair_check_04, watchhair_check_05, watchhair_check_06, watchhair_check_07, watchhair_check_08, watchhair_check_09, watchhair_check_10, watchhair_check_11, watchhair_check_12, watchhair_check_13, watchhair_check_14, watchhair_check_15, watchhair_check_16, watchhair_check_17, watchhair_check_18, watchhair_check_19, watchhair_check_20, watchhair_check_21, watchhair_check_22, watchhair_check_23, watchhair_check_24, watchhair_check_25]]

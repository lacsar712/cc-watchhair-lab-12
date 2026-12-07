# -*- coding: utf-8 -*-
"""改日差意图 · 切流账册物化包与同事务双写核心。

铁律：改日差必须同事务写走字目标（rate_run.spd_s）并刷新等时引用
（isochron_test.rate_ref_*）。缺刷新则整笔回滚，正式侧零增。
两路：
  alpha 甲路——直写，缺刷新整笔回滚；
  beta  乙路——意图先沉账册 staged（正式侧零写入），升正时才同事务双写。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from db import connect, now_iso

OPEN_STATES = ("staged", "promoted")


class DriftConflict(Exception):
    """同批双改争用：另一调度已占该批/该行，当前请求拒。"""


def _find_rate(conn: sqlite3.Connection, rate_no: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM rate_run WHERE rate_no=?", (rate_no,)).fetchone()
    if row is None:
        raise ValueError(f"走字记录不存在: {rate_no}")
    return row


def _iso_rows(conn: sqlite3.Connection, bal_no: str):
    return conn.execute(
        "SELECT * FROM isochron_test WHERE bal_no=? ORDER BY id", (bal_no,)
    ).fetchall()


def _insert_ledger(conn, *, batch_no, rate, new_spd, mode, state, refresh_done, reason, actor):
    cur = conn.execute(
        """INSERT INTO drift_ledger
           (batch_no, rate_no, bal_no, old_spd_s, new_spd_s, mode, state,
            refresh_done, reason, actor, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (batch_no, rate["rate_no"], rate["bal_no"], float(rate["spd_s"]), float(new_spd),
         mode, state, 1 if refresh_done else 0, reason, actor, now_iso(), now_iso()),
    )
    return int(cur.lastrowid)


def _try_open_batch(conn, batch_no: str) -> None:
    """同批只许一条开放意图（staged/promoted）；冲突抛 DriftConflict。"""
    row = conn.execute(
        "SELECT id, state FROM drift_ledger WHERE batch_no=? AND state IN (?,?)",
        (batch_no, "staged", "promoted"),
    ).fetchone()
    if row is not None:
        raise DriftConflict(f"批号 {batch_no} 已有未决改日差意图（{row['state']}），同批双改拒")


def _acquire_lock(conn, batch_no: str) -> None:
    """单行调度锁：同刻只许一路改日差事务。"""
    row = conn.execute("SELECT holder_batch FROM drift_lock WHERE id=1").fetchone()
    if row is not None and row["holder_batch"]:
        raise DriftConflict(f"改日差调度锁被 {row['holder_batch']} 占用，双改只许一路")
    conn.execute(
        "UPDATE drift_lock SET holder_batch=?, locked_at=? WHERE id=1",
        (batch_no, now_iso()),
    )


def _release_lock(conn) -> None:
    conn.execute("UPDATE drift_lock SET holder_batch=NULL, locked_at=NULL WHERE id=1")


def _dual_write(conn, rate: sqlite3.Row, new_spd: float) -> int:
    """同事务：走字目标 + 等时引用双写。返回刷新的等时引用条数。"""
    cur = conn.execute(
        "UPDATE rate_run SET spd_s=?, row_ver=row_ver+1, updated_at=? WHERE id=? AND row_ver=?",
        (float(new_spd), now_iso(), rate["id"], rate["row_ver"]),
    )
    if cur.rowcount != 1:
        raise DriftConflict("走字目标已被另一调度改动，乐观版本冲突，本路拒")
    iso_rows = _iso_rows(conn, rate["bal_no"])
    if not iso_rows:
        raise ValueError("等时引用缺失：该 bal_no 下无等时册记录，禁止只改走字不刷等时")
    conn.execute(
        """UPDATE isochron_test
           SET rate_ref_id=?, rate_ref_no=?, ref_spd_s=?, ref_fresh=1, updated_at=?
           WHERE bal_no=?""",
        (rate["id"], rate["rate_no"], float(new_spd), now_iso(), rate["bal_no"]),
    )
    return len(iso_rows)


def stage_drift(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """乙路：意图沉切流账册，正式侧零写入。"""
    batch_no = str(payload.get("batch_no") or "").strip()
    rate_no = str(payload.get("rate_no") or "").strip()
    if not batch_no:
        raise ValueError("batch_no不能为空")
    if not rate_no:
        raise ValueError("rate_no不能为空")
    new_spd = float(payload["new_spd_s"])
    try:
        with connect() as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                _try_open_batch(conn, batch_no)
                rate = _find_rate(conn, rate_no)
                ledger_id = _insert_ledger(
                    conn, batch_no=batch_no, rate=rate, new_spd=new_spd,
                    mode="beta", state="staged", refresh_done=False,
                    reason="切流账册待升正", actor=actor,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    except sqlite3.IntegrityError as e:
        raise DriftConflict(f"同批意图唯一约束冲突: {e}") from e
    return get_ledger(ledger_id)


def promote_drift(batch_no: str, actor: str) -> dict[str, Any]:
    """乙路升正：账册包转 promoted，同事务双写正式侧。"""
    batch_no = str(batch_no or "").strip()
    if not batch_no:
        raise ValueError("batch_no不能为空")
    with connect() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            led = conn.execute(
                "SELECT * FROM drift_ledger WHERE batch_no=? ORDER BY id DESC LIMIT 1",
                (batch_no,),
            ).fetchone()
            if led is None:
                raise ValueError(f"账册无此切流包: {batch_no}")
            if led["state"] != "staged":
                raise DriftConflict(f"切流包状态为 {led['state']}，不可重复升正")
            _acquire_lock(conn, batch_no)
            rate = _find_rate(conn, led["rate_no"])
            _dual_write(conn, rate, led["new_spd_s"])
            conn.execute(
                "UPDATE drift_ledger SET state='promoted', refresh_done=1, reason=NULL, updated_at=? WHERE id=?",
                (now_iso(), led["id"]),
            )
            conn.execute(
                "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) "
                "VALUES (?,?,?,?,?,?)",
                ("drift_ledger", led["id"], "promote",
                 f"乙路升正 {batch_no}: {led['old_spd_s']} -> {led['new_spd_s']}，等时引用已同事务刷新",
                 actor, now_iso()),
            )
            _release_lock(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            _safe_release_lock()
            raise
    return get_ledger(led["id"])


def change_drift(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """甲路直写。refresh_refs 缺省视为缺刷新 -> 整笔回滚，正式零增。"""
    batch_no = str(payload.get("batch_no") or "").strip()
    rate_no = str(payload.get("rate_no") or "").strip()
    if not batch_no:
        raise ValueError("batch_no不能为空")
    if not rate_no:
        raise ValueError("rate_no不能为空")
    new_spd = float(payload["new_spd_s"])
    refresh = bool(payload.get("refresh_refs"))
    with connect() as conn:
        ledger_id = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            _try_open_batch(conn, batch_no)
            _acquire_lock(conn, batch_no)
            rate = _find_rate(conn, rate_no)
            if not refresh:
                # 拒因先落账册，随后整笔回滚业务写；账册痕由独立短事务保留
                reason = "缺等时引用刷新：改日差必须同事务刷新等时引用，缺刷新正式零增"
                ledger_id = _insert_ledger(
                    conn, batch_no=batch_no, rate=rate, new_spd=new_spd,
                    mode="alpha", state="rejected", refresh_done=False,
                    reason=reason, actor=actor,
                )
                conn.rollback()
                _safe_release_lock()
                _persist_rejected(batch_no, rate, new_spd, reason, actor)
                raise ValueError(reason)
            _dual_write(conn, rate, new_spd)
            ledger_id = _insert_ledger(
                conn, batch_no=batch_no, rate=rate, new_spd=new_spd,
                mode="alpha", state="promoted", refresh_done=True,
                reason=None, actor=actor,
            )
            conn.execute(
                "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) "
                "VALUES (?,?,?,?,?,?)",
                ("drift_ledger", ledger_id, "promote",
                 f"甲路直写 {batch_no}: {rate['spd_s']} -> {new_spd}，等时引用已同事务刷新",
                 actor, now_iso()),
            )
            _release_lock(conn)
            conn.commit()
        except DriftConflict:
            conn.rollback()
            _safe_release_lock()
            raise
        except sqlite3.IntegrityError as e:
            conn.rollback()
            _safe_release_lock()
            raise DriftConflict(f"同批双改约束冲突: {e}") from e
        except ValueError:
            raise
        except Exception:
            conn.rollback()
            _safe_release_lock()
            raise
    led = get_ledger(ledger_id)
    from services import rates_svc
    item = rates_svc.get_item(rate["id"])
    return {"item": item, "ledger": led}


def _persist_rejected(batch_no, rate, new_spd, reason, actor) -> None:
    """甲路拒因独立短事务留痕（业务事务已回滚，正式侧仍零写入）。"""
    with connect() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            _insert_ledger(
                conn, batch_no=batch_no, rate=rate, new_spd=new_spd,
                mode="alpha", state="rejected", refresh_done=False,
                reason=reason, actor=actor,
            )
            conn.commit()
        except sqlite3.IntegrityError:
            # 同批已存在开放意图，拒痕不重复建
            conn.rollback()


def _safe_release_lock() -> None:
    try:
        with connect() as c:
            c.execute("UPDATE drift_lock SET holder_batch=NULL, locked_at=NULL WHERE id=1")
            c.commit()
    except Exception:
        pass


def get_ledger(ledger_id: int) -> dict[str, Any]:
    with connect() as conn:
        r = conn.execute("SELECT * FROM drift_ledger WHERE id=?", (ledger_id,)).fetchone()
    return dict(r) if r else {}


def ledger_by_batch(batch_no: str) -> dict[str, Any]:
    with connect() as conn:
        r = conn.execute(
            "SELECT * FROM drift_ledger WHERE batch_no=? ORDER BY id DESC LIMIT 1",
            (batch_no,),
        ).fetchone()
    return dict(r) if r else {}


def rejects_for_rate(rate_no: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT batch_no, reason, actor, created_at FROM drift_ledger "
            "WHERE rate_no=? AND state='rejected' ORDER BY id DESC",
            (rate_no,),
        ).fetchall()
    return [dict(r) for r in rows]

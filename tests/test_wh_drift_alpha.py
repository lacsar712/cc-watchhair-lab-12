# -*- coding: utf-8 -*-
"""甲路红灯：改日差必须同事务写走字目标并刷新等时引用；缺刷新整笔回滚，正式侧零增。

三红之一 · 落在走字席（rates_svc）。半修态下本模块自查必须继续红，不许假绿。
"""
from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("WATCHHAIR_DATA", str(tmp_path))
    monkeypatch.setenv("LAB_FRONTEND", str(Path(__file__).resolve().parents[1] / "frontend"))
    from seed import seed_data
    from services import rates_svc, isochrons_svc
    seed_data()
    rate = rates_svc.create_item(
        {"rate_no": "RATE-A1", "bal_no": "BAL-A1", "spd_s": 2.0, "status": "正式", "note": "甲路夹具"},
        "dispatcher",
    )
    iso = isochrons_svc.create_item(
        {"iso_no": "ISO-A1", "bal_no": "BAL-A1", "delta_s": 0.5, "status": "正式"},
        "dispatcher",
    )
    isochrons_svc.bind_rate_ref(iso["id"], rate["id"], "dispatcher")
    return {"rate_id": rate["id"], "iso_id": iso["id"]}


def _rate(lab, rate_id):
    from services import rates_svc
    return rates_svc.get_item(rate_id)


def _iso(lab, iso_id):
    from services import isochrons_svc
    return isochrons_svc.get_item(iso_id)


def test_alpha_missing_refresh_full_rollback_formal_zero_growth(lab):
    """缺刷新：整笔回滚——走字目标不动、等时引用停旧、拒因落账。"""
    from services import rates_svc
    before_rate = _rate(lab, lab["rate_id"])
    before_iso = _iso(lab, lab["iso_id"])

    with pytest.raises(ValueError):
        rates_svc.change_drift(
            {"batch_no": "BATCH-A-REJ", "rate_no": "RATE-A1", "new_spd_s": 3.5, "refresh_refs": False},
            "dispatcher",
        )

    after_rate = _rate(lab, lab["rate_id"])
    after_iso = _iso(lab, lab["iso_id"])
    # 正式目标零增
    assert after_rate["spd_s"] == before_rate["spd_s"] == 2.0
    # 等时引用停旧
    assert after_iso["ref_spd_s"] == before_iso["ref_spd_s"] == 2.0
    assert after_iso["ref_fresh"] == 1
    # 拒因在走字详情
    rejects = after_rate.get("drift_rejects") or []
    assert rejects and any("等时引用" in str(r) for r in rejects)
    # 账册留 rejected 痕，正式侧无 promoted
    from db import connect
    with connect() as conn:
        rows = conn.execute(
            "SELECT state, refresh_done, reason FROM drift_ledger WHERE batch_no=?",
            ("BATCH-A-REJ",),
        ).fetchall()
    assert rows and all(dict(r)["state"] == "rejected" for r in rows)
    assert all(dict(r)["refresh_done"] == 0 for r in rows)


def test_alpha_together_writes_target_and_refreshes_refs(lab):
    """同事务双写：走字目标与等时引用一起进正式，账册 promoted。"""
    from services import rates_svc, isochrons_svc
    out = rates_svc.change_drift(
        {"batch_no": "BATCH-A-OK", "rate_no": "RATE-A1", "new_spd_s": 4.0, "refresh_refs": True},
        "dispatcher",
    )
    assert out["item"]["spd_s"] == 4.0

    rate = _rate(lab, lab["rate_id"])
    iso = _iso(lab, lab["iso_id"])
    assert rate["spd_s"] == 4.0
    assert iso["ref_spd_s"] == 4.0
    assert iso["ref_fresh"] == 1
    assert iso["rate_ref_no"] == "RATE-A1"

    targets = isochrons_svc.target_set("BAL-A1")
    assert targets and all(not t["stale"] for t in targets)

    from db import connect
    with connect() as conn:
        led = conn.execute(
            "SELECT state, refresh_done, mode FROM drift_ledger WHERE batch_no=?",
            ("BATCH-A-OK",),
        ).fetchone()
    assert dict(led) == {"state": "promoted", "refresh_done": 1, "mode": "alpha"}


def test_alpha_half_fix_three_modules_keep_red(lab):
    """半修：只改走字目标不刷等时引用——走字席自查必须红（另两册在各自测试钉）。"""
    from db import connect
    from services import rates_svc, isochrons_svc, hair_gate
    with connect() as conn:
        conn.execute("UPDATE rate_run SET spd_s=9.9 WHERE id=?", (lab["rate_id"],))
        conn.commit()

    rr = rates_svc.drift_readiness()
    assert rr["ok"] is False and rr["items"]
    ir = isochrons_svc.drift_readiness()
    assert ir["ok"] is False and ir["items"]
    gr = hair_gate.drift_readiness()
    assert gr["ok"] is False and gr["items"]

    # 等时性测仍读旧目标，不读假新目标
    targets = isochrons_svc.target_set("BAL-A1")
    t = next(x for x in targets if x["iso_no"] == "ISO-A1")
    assert t["stale"] is True
    assert t["ref_spd_s"] == 2.0 and t["live_spd_s"] == 9.9


def test_alpha_half_fix_cert_has_no_fake_new_target_badge(lab):
    """检定闸：半修态不得挂假新目标徽。"""
    from db import connect
    from services import certs_svc, hair_gate
    certs_svc.create_item(
        {"cert_no": "CERT-A1", "rate_no": "RATE-A1", "seal_code": "SEAL-A1", "status": "草稿"},
        "dispatcher",
    )
    with connect() as conn:
        conn.execute("UPDATE rate_run SET spd_s=9.9 WHERE id=?", (lab["rate_id"],))
        conn.commit()

    snap = hair_gate.snapshot("BATCH-A-HALF")
    rate_rows = snap["pages"]["rates"]
    cert_rows = snap["pages"]["certs"]
    assert all(r.get("target_badge") != "新目标" for r in rate_rows if r["rate_no"] == "RATE-A1")
    assert all(r.get("target_badge") != "新目标" for r in cert_rows if r["rate_no"] == "RATE-A1")
    drift_checks = [c for c in snap["readiness"]["checks"] if "drift" in c["title"]]
    assert drift_checks and all(c["ok"] is False for c in drift_checks)


def test_alpha_reject_reason_visible_in_rate_detail(lab):
    """拒因在走字详情：详情对象带 drift_rejects 文案。"""
    from services import rates_svc
    with pytest.raises(ValueError):
        rates_svc.change_drift(
            {"batch_no": "BATCH-A-DETAIL", "rate_no": "RATE-A1", "new_spd_s": 5.0, "refresh_refs": False},
            "dispatcher",
        )
    detail = rates_svc.get_item(lab["rate_id"])
    assert detail.get("drift_rejects")
    assert any("BATCH-A-DETAIL" in str(r) or "等时引用" in str(r) for r in detail["drift_rejects"])

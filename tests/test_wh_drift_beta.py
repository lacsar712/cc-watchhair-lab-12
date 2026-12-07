# -*- coding: utf-8 -*-
"""乙路红灯：改日差意图沉切流账册物化包，正式侧零写入；升正完成后等时改读新目标集合。

三红之二 · 落在等时册（isochrons_svc）与 hair_gate 物化门闩。
半修（只改走字目标不刷等时引用）时，等时册假绿须继续红。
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
        {"rate_no": "RATE-B1", "bal_no": "BAL-B1", "spd_s": 1.0, "status": "正式", "note": "乙路夹具"},
        "dispatcher",
    )
    iso = isochrons_svc.create_item(
        {"iso_no": "ISO-B1", "bal_no": "BAL-B1", "delta_s": 0.3, "status": "正式"},
        "dispatcher",
    )
    isochrons_svc.bind_rate_ref(iso["id"], rate["id"], "dispatcher")
    return {"rate_id": rate["id"], "iso_id": iso["id"]}


def test_beta_staging_writes_zero_formal_rows(lab):
    """切流：意图只进账册物化包，rate_run 与 isochron_test 正式侧零写入。"""
    from services import rates_svc
    before_rate = rates_svc.get_item(lab["rate_id"])

    staged = rates_svc.stage_drift(
        {"batch_no": "BATCH-B-STG", "rate_no": "RATE-B1", "new_spd_s": 7.0},
        "dispatcher",
    )
    assert staged["state"] == "staged"
    assert staged["refresh_done"] == 0

    from services import isochrons_svc
    from db import connect
    assert rates_svc.get_item(lab["rate_id"])["spd_s"] == before_rate["spd_s"] == 1.0
    iso = isochrons_svc.get_item(lab["iso_id"])
    assert iso["ref_spd_s"] == 1.0 and iso["ref_fresh"] == 1
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) AS c FROM drift_ledger WHERE state='promoted'").fetchone()["c"]
        touched_rate = conn.execute(
            "SELECT spd_s FROM rate_run WHERE id=?", (lab["rate_id"],)
        ).fetchone()["spd_s"]
    assert n == 0
    assert touched_rate == 1.0


def test_beta_promote_dual_writes_and_new_target_set(lab):
    """升正完成：同事务刷走字目标+等时引用，等时改读新目标集合。"""
    from services import rates_svc, isochrons_svc
    rates_svc.stage_drift(
        {"batch_no": "BATCH-B-PROMO", "rate_no": "RATE-B1", "new_spd_s": 8.0},
        "dispatcher",
    )
    out = rates_svc.promote_drift("BATCH-B-PROMO", "dispatcher")
    assert out["state"] == "promoted"
    assert out["refresh_done"] == 1

    assert rates_svc.get_item(lab["rate_id"])["spd_s"] == 8.0
    iso = isochrons_svc.get_item(lab["iso_id"])
    assert iso["ref_spd_s"] == 8.0 and iso["ref_fresh"] == 1
    targets = isochrons_svc.target_set("BAL-B1")
    assert all(t["spd_s"] == 8.0 and not t["stale"] for t in targets)


def test_beta_hair_gate_must_not_promote_unrefreshed_refs(lab):
    """失败测乙：hair_gate 不得把未刷引用刷成齐套——staged 态齐套门闩仍红。"""
    from services import rates_svc, hair_gate
    rates_svc.stage_drift(
        {"batch_no": "BATCH-B-GATE", "rate_no": "RATE-B1", "new_spd_s": 6.5},
        "dispatcher",
    )
    snap = hair_gate.snapshot("BATCH-B-GATE")
    drift_checks = [c for c in snap["readiness"]["checks"] if "drift" in c["title"]]
    assert drift_checks and all(c["ok"] is False for c in drift_checks)
    assert hair_gate.drift_readiness()["ok"] is False

    # 账册内 staged 包可见，但不得伪装成 promoted
    pack = hair_gate.drift_pack("BATCH-B-GATE")
    assert pack["state"] == "staged"
    assert pack["formal_written"] == 0


def test_beta_half_fix_isochron_readiness_keeps_red(lab):
    """半修只改走字目标不刷等时引用：等时册假绿继续红。"""
    from db import connect
    from services import isochrons_svc, hair_gate
    with connect() as conn:
        conn.execute("UPDATE rate_run SET spd_s=12.0 WHERE id=?", (lab["rate_id"],))
        conn.commit()

    r = isochrons_svc.drift_readiness()
    assert r["ok"] is False
    assert any("等时" in str(i) or "引用" in str(i) for i in r["items"])

    targets = isochrons_svc.target_set("BAL-B1")
    t = next(x for x in targets if x["iso_no"] == "ISO-B1")
    assert t["stale"] is True

    g = hair_gate.drift_readiness()
    assert g["ok"] is False


def test_beta_promote_rejects_stale_repromotion(lab):
    """同批二次升正必须拒：只有一路能升正。"""
    from services import rates_svc
    from services.drift_intent import DriftConflict
    rates_svc.stage_drift(
        {"batch_no": "BATCH-B-ONCE", "rate_no": "RATE-B1", "new_spd_s": 3.0},
        "dispatcher",
    )
    rates_svc.promote_drift("BATCH-B-ONCE", "dispatcher")
    with pytest.raises(DriftConflict):
        rates_svc.promote_drift("BATCH-B-ONCE", "dispatcher")


def test_beta_duplicate_stage_same_batch_rejected(lab):
    """同批重复沉切：账册唯一约束兜底，重复意图拒。"""
    from services import rates_svc
    from services.drift_intent import DriftConflict
    rates_svc.stage_drift(
        {"batch_no": "BATCH-B-DUP", "rate_no": "RATE-B1", "new_spd_s": 3.0},
        "dispatcher",
    )
    with pytest.raises(DriftConflict):
        rates_svc.stage_drift(
            {"batch_no": "BATCH-B-DUP", "rate_no": "RATE-B1", "new_spd_s": 4.0},
            "dispatcher",
        )

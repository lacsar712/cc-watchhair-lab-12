# -*- coding: utf-8 -*-
"""争用红灯：双调度抢同一批双改，只允许一路成功（账册唯一 + 走字乐观版本）。

三红之三 · 落在检定闸（hair_gate 齐套门闩）与并发写口。
"""
from __future__ import annotations

import json
import threading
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
        {"rate_no": "RATE-R1", "bal_no": "BAL-R1", "spd_s": 1.0, "status": "正式", "note": "争用夹具"},
        "dispatcher",
    )
    iso = isochrons_svc.create_item(
        {"iso_no": "ISO-R1", "bal_no": "BAL-R1", "delta_s": 0.2, "status": "正式"},
        "dispatcher",
    )
    isochrons_svc.bind_rate_ref(iso["id"], rate["id"], "dispatcher")
    return {"rate_id": rate["id"], "iso_id": iso["id"]}


def test_race_alpha_same_batch_only_one_wins(lab):
    """同批双改（甲路直写）：只一路成功，另一路冲突拒，正式目标只落一次值。"""
    from services import rates_svc
    from services.drift_intent import DriftConflict

    results: list[tuple[str, object]] = []
    barrier = threading.Barrier(2)

    def w(spd):
        barrier.wait()
        try:
            results.append(("ok", rates_svc.change_drift(
                {"batch_no": "BATCH-R-ALPHA", "rate_no": "RATE-R1",
                 "new_spd_s": spd, "refresh_refs": True},
                "dispatcher",
            )))
        except Exception as e:  # noqa: BLE001
            results.append(("err", e))

    t1 = threading.Thread(target=w, args=(6.0,))
    t2 = threading.Thread(target=w, args=(7.0,))
    t1.start(); t2.start(); t1.join(); t2.join()

    oks = [r for r in results if r[0] == "ok"]
    errs = [r for r in results if r[0] == "err"]
    assert len(oks) == 1 and len(errs) == 1
    assert isinstance(errs[0][1], DriftConflict)

    rate = rates_svc.get_item(lab["rate_id"])
    assert rate["spd_s"] in (6.0, 7.0)
    from db import connect
    with connect() as conn:
        led = conn.execute(
            "SELECT state, COUNT(*) AS c FROM drift_ledger WHERE batch_no=? GROUP BY state",
            ("BATCH-R-ALPHA",),
        ).fetchall()
    states = {dict(r)["state"]: dict(r)["c"] for r in led}
    assert states.get("promoted") == 1


def test_race_beta_double_stage_same_batch_only_one(lab):
    """同批双沉切：账册唯一约束下只一条 staged。"""
    from services import rates_svc
    from services.drift_intent import DriftConflict
    results: list[tuple[str, object]] = []
    barrier = threading.Barrier(2)

    def w(spd):
        barrier.wait()
        try:
            results.append(("ok", rates_svc.stage_drift(
                {"batch_no": "BATCH-R-BETA", "rate_no": "RATE-R1", "new_spd_s": spd},
                "dispatcher",
            )))
        except Exception as e:  # noqa: BLE001
            results.append(("err", e))

    t1 = threading.Thread(target=w, args=(8.0,))
    t2 = threading.Thread(target=w, args=(9.0,))
    t1.start(); t2.start(); t1.join(); t2.join()

    assert len([r for r in results if r[0] == "ok"]) == 1
    assert isinstance([r for r in results if r[0] == "err"][0][1], DriftConflict)

    from db import connect
    with connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS c FROM drift_ledger WHERE batch_no=? AND state='staged'",
            ("BATCH-R-BETA",),
        ).fetchone()["c"]
    assert n == 1


def test_race_double_promote_only_one(lab):
    """双调度同时升正同一切流包：只一路升正。"""
    from services import rates_svc
    from services.drift_intent import DriftConflict
    rates_svc.stage_drift(
        {"batch_no": "BATCH-R-PROMO", "rate_no": "RATE-R1", "new_spd_s": 4.5},
        "dispatcher",
    )
    results: list[tuple[str, object]] = []
    barrier = threading.Barrier(2)

    def w():
        barrier.wait()
        try:
            results.append(("ok", rates_svc.promote_drift("BATCH-R-PROMO", "dispatcher")))
        except Exception as e:  # noqa: BLE001
            results.append(("err", e))

    t1 = threading.Thread(target=w)
    t2 = threading.Thread(target=w)
    t1.start(); t2.start(); t1.join(); t2.join()

    assert len([r for r in results if r[0] == "ok"]) == 1
    assert isinstance([r for r in results if r[0] == "err"][0][1], DriftConflict)
    rate = rates_svc.get_item(lab["rate_id"])
    assert rate["spd_s"] == 4.5


def test_race_http_double_change_one_200_one_409(lab):
    """日差引用并发双请求（HTTP 口）：一个 200 一个 409，账实一致。"""
    from http_core import handle
    from auth import login

    token = login("dispatcher", "watchhair")
    headers = {"X-Watchhair-Token": token}
    results: list[tuple[int, dict]] = []
    barrier = threading.Barrier(2)

    def call(spd):
        barrier.wait()
        st, body, *_ = handle(
            "POST", "/api/rates/drift",
            {"batch_no": "BATCH-R-HTTP", "rate_no": "RATE-R1",
             "new_spd_s": spd, "refresh_refs": True},
            {}, headers,
        )
        results.append((st, json.loads(body.decode())))

    t1 = threading.Thread(target=call, args=(10.0,))
    t2 = threading.Thread(target=call, args=(11.0,))
    t1.start(); t2.start(); t1.join(); t2.join()

    statuses = sorted(s for s, _ in results)
    assert statuses == [200, 409]

    from services import rates_svc, isochrons_svc
    rate = rates_svc.get_item(lab["rate_id"])
    iso = isochrons_svc.get_item(lab["iso_id"])
    assert rate["spd_s"] == iso["ref_spd_s"]
    assert iso["ref_fresh"] == 1

    from db import connect
    with connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS c FROM drift_ledger WHERE batch_no=? AND state='promoted'",
            ("BATCH-R-HTTP",),
        ).fetchone()["c"]
    assert n == 1

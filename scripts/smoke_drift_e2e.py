#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端冒烟：起内存数据目录的真实 HTTP 服务，走通五页链与改日差两路。

仅用标准库；数据目录独立于仓库，脚本在 scripts/ 下，不 import 被测目录以外代码。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))

DATA_DIR = tempfile.mkdtemp(prefix="wh-smoke-")
os.environ["WATCHHAIR_DATA"] = DATA_DIR
os.environ["WATCHHAIR_PORT"] = "14399"
LAB_FRONTEND = os.path.join(os.path.dirname(__file__), "..", "frontend")
os.environ["LAB_FRONTEND"] = os.path.abspath(LAB_FRONTEND)

import tornado.ioloop  # noqa: E402
from main import create_app  # noqa: E402

BASE = "http://127.0.0.1:14399"


def req(method, path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Watchhair-Token"] = token
    r = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers=headers, method=method,
    )
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            raw = resp.read().decode()
            ctype = resp.headers.get("Content-Type", "")
            data = json.loads(raw) if "application/json" in ctype else {"_html": raw[:80]}
            return resp.status, data
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "{}"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_text": raw[:80]}


def main():
    app = create_app()
    app.listen(14399, address="127.0.0.1")
    loop = tornado.ioloop.IOLoop.current()
    th = threading.Thread(target=loop.start, daemon=True)
    th.start()
    time.sleep(0.8)

    checks = []

    def record(name, ok, detail=""):
        checks.append((name, ok, detail))
        print(("PASS" if ok else "FAIL"), name, detail)

    st, body = req("POST", "/api/login", {"username": "dispatcher", "password": "watchhair"})
    token = body.get("token", "")
    record("登录", st == 200 and bool(token))

    # 主链五页 HTML 可开（走时走字→等时性测→摆轮装校→温度补偿→位差测）
    for page in ("rates", "isochrons", "balances", "temps", "positions"):
        st2, _ = req("GET", f"/{page}.html", token=token)
        record(f"五页·{page}", st2 == 200)

    # 夹具：正式走字目标 + 等时引用
    st, b = req("POST", "/api/rates", {"rate_no": "RATE-E2E", "bal_no": "BAL-E2E",
                                       "spd_s": 2.0, "status": "正式"}, token)
    rate_id = b["item"]["id"]
    st, b = req("POST", "/api/isochrons", {"iso_no": "ISO-E2E", "bal_no": "BAL-E2E",
                                           "delta_s": 0.4, "status": "正式"}, token)
    iso_id = b["item"]["id"]
    from services import isochrons_svc
    isochrons_svc.bind_rate_ref(iso_id, rate_id, "dispatcher")

    # 甲路缺刷新：400，正式目标不动，拒因在详情
    st, b = req("POST", "/api/rates/drift",
                {"batch_no": "E2E-REJ", "rate_no": "RATE-E2E", "new_spd_s": 9.0,
                 "refresh_refs": False}, token)
    record("甲路缺刷被拒(400)", st == 400, str(b.get("error"))[:20])
    st, b = req("GET", "/api/rates", token=token)
    row = next(x for x in b["items"] if x["rate_no"] == "RATE-E2E")
    record("正式目标不动", row["spd_s"] == 2.0)
    record("拒因在走字详情/列表", bool(row.get("drift_rejects")))

    # 甲路同事务双写
    st, b = req("POST", "/api/rates/drift",
                {"batch_no": "E2E-OK", "rate_no": "RATE-E2E", "new_spd_s": 5.0,
                 "refresh_refs": True}, token)
    record("甲路双写(200)", st == 200)
    from services import rates_svc, isochrons_svc as iso_svc
    record("走字目标已更新", rates_svc.get_item(rate_id)["spd_s"] == 5.0)
    record("等时引用同刷", iso_svc.get_item(iso_id)["ref_spd_s"] == 5.0
           and iso_svc.get_item(iso_id)["ref_fresh"] == 1)

    # 乙路切流：staged 正式零写入，再升正
    st, b = req("POST", "/api/rates/drift/stage",
                {"batch_no": "E2E-STG", "rate_no": "RATE-E2E", "new_spd_s": 6.5}, token)
    record("乙路沉切(200)", st == 200 and b["item"]["state"] == "staged")
    record("沉切正式零写入", rates_svc.get_item(rate_id)["spd_s"] == 5.0)
    st, b = req("POST", "/api/rates/drift/promote/E2E-STG", {}, token)
    record("乙路升正(200)", st == 200 and b["item"]["state"] == "promoted")
    record("升正后等时读新目标", iso_svc.get_item(iso_id)["ref_spd_s"] == 6.5)

    # 门闩快照：E2E 夹具齐套、无假新目标徽；红项只允许来自未挂引用的种子行
    st, snap = req("GET", "/api/gate/snapshot?ref=E2E", token=token)
    drift_checks = [c for c in snap["readiness"]["checks"] if "drift" in c["title"]]
    red_detail = "；".join(c["detail"] for c in drift_checks if not c["ok"])
    record("门闩红项仅来自未挂引用种子行", "RATE-E2E" not in red_detail, red_detail[:60])
    cert_like = [r for r in snap["pages"]["rates"] if r["rate_no"] == "RATE-E2E"]
    record("走字目标徽=新目标", all(r.get("target_badge") == "新目标" for r in cert_like))

    # 真实 HTTP 并发双请求：同批双改一 200 一 409，账实一致
    race_out: list[tuple[int, dict]] = []
    bar = threading.Barrier(2)

    def race_call(spd):
        bar.wait()
        race_out.append(req("POST", "/api/rates/drift", {
            "batch_no": "E2E-RACE", "rate_no": "RATE-E2E",
            "new_spd_s": spd, "refresh_refs": True}, token))

    t1 = threading.Thread(target=race_call, args=(7.1,))
    t2 = threading.Thread(target=race_call, args=(7.2,))
    t1.start(); t2.start(); t1.join(); t2.join()
    record("并发双改一200一409", sorted(s for s, _ in race_out) == [200, 409])
    final_rate = rates_svc.get_item(rate_id)["spd_s"]
    final_ref = iso_svc.get_item(iso_id)["ref_spd_s"]
    record("跨表双写账实一致", final_rate == final_ref and final_rate in (7.1, 7.2),
           f"{final_rate}=={final_ref}")

    loop.add_callback(loop.stop)
    failed = [c for c in checks if not c[1]]
    print(f"\n合计 {len(checks)} 项，失败 {len(failed)} 项")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

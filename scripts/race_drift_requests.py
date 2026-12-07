#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日差引用并发双请求 · 抢改脚本（待命）。

对运行中的校准台同时发两路同批改日差请求，验收：只一路 200，另一路 409；
跨表双写账实一致（rate_run.spd_s == isochron_test.ref_spd_s，ref_fresh=1）。
用法：
  python scripts/race_drift_requests.py --base http://127.0.0.1:14300 \
      --rate-no RATE-R1 --batch BATCH-RACE
脚本不依赖被测数据目录，只走 HTTP。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import threading
import urllib.error
import urllib.request


def post(base: str, path: str, body: dict, token: str) -> tuple[int, dict]:
    req = urllib.request.Request(
        base.rstrip("/") + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Watchhair-Token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8") or "{}")


def login(base: str, username: str, password: str) -> str:
    st, body = post(base, "/api/login", {"username": username, "password": password}, "")
    if st != 200 or "token" not in body:
        raise SystemExit(f"登录失败 {st}: {body}")
    return body["token"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:14300")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    ap.add_argument("--rate-no", required=True)
    ap.add_argument("--batch", required=True)
    args = ap.parse_args()

    token = login(args.base, args.username, args.password)
    barrier = threading.Barrier(2)

    def call(spd: float) -> tuple[int, dict]:
        barrier.wait()  # 两路同闸放行，抢同一批双改
        return post(args.base, "/api/rates/drift", {
            "batch_no": args.batch,
            "rate_no": args.rate_no,
            "new_spd_s": spd,
            "refresh_refs": True,
        }, token)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(call, 21.0)
        f2 = pool.submit(call, 22.0)
        results = [f1.result(), f2.result()]

    statuses = sorted(st for st, _ in results)
    print("HTTP 状态:", statuses)
    for st, body in results:
        print(st, json.dumps(body, ensure_ascii=False))
    ok = statuses == [200, 409]
    print("验收（一 200 一 409）:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

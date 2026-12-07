# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("WATCHHAIR_DATA") or "/data")
DB_PATH = DATA / "watchhair.sqlite3"


def _db_path() -> Path:
    # 动态读取：测试会通过环境变量切换数据目录；生产环境变量恒定，行为不变。
    return Path(os.environ.get("WATCHHAIR_DATA") or "/data") / "watchhair.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS movement_in(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  move_no TEXT NOT NULL,
  caliber TEXT NOT NULL,
  qty REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS hairspring_pick(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  hair_no TEXT NOT NULL,
  move_no TEXT NOT NULL,
  spring_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS balance_fit(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bal_no TEXT NOT NULL,
  hair_no TEXT NOT NULL,
  amp_deg REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS isochron_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  iso_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  delta_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS position_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pos_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  pos_delta REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS temp_comp(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  temp_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  comp_ppm REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS rate_run(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rate_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  spd_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS final_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL,
  rate_no TEXT NOT NULL,
  seal_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS drift_ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT NOT NULL,
  rate_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  old_spd_s REAL NOT NULL,
  new_spd_s REAL NOT NULL,
  mode TEXT NOT NULL,
  state TEXT NOT NULL,
  refresh_done INTEGER NOT NULL DEFAULT 0,
  reason TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_drift_ledger_open_batch
  ON drift_ledger(batch_no) WHERE state IN ('staged', 'promoted');
CREATE TABLE IF NOT EXISTS drift_lock(
  id INTEGER PRIMARY KEY CHECK (id = 1),
  holder_batch TEXT,
  locked_at TEXT
);
INSERT OR IGNORE INTO drift_lock(id, holder_batch, locked_at) VALUES (1, NULL, NULL);
"""

# 老库补列（CREATE TABLE IF NOT EXISTS 不会给既有表加列）。
_COLUMN_PATCHES = (
    ("isochron_test", "rate_ref_id", "INTEGER"),
    ("isochron_test", "rate_ref_no", "TEXT"),
    ("isochron_test", "ref_spd_s", "REAL"),
    ("isochron_test", "ref_fresh", "INTEGER NOT NULL DEFAULT 0"),
    ("rate_run", "row_ver", "INTEGER NOT NULL DEFAULT 1"),
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        for table, column, decl in _COLUMN_PATCHES:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()

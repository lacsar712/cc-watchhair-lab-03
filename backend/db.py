# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("WATCHHAIR_DATA") or "/data")
DB_PATH = DATA / "watchhair.sqlite3"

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
  updated_at TEXT,
  handover_state TEXT NOT NULL DEFAULT '未交班',
  handover_reason TEXT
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
-- 拉绍德封交班 · 工位封印（按号牌 + 侧别落印；left=左侧 / right=右侧）
CREATE TABLE IF NOT EXISTS station_seal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  seal_no TEXT NOT NULL,
  move_no TEXT NOT NULL,
  side TEXT NOT NULL,
  side_label TEXT,
  seal_code TEXT,
  voucher_no TEXT,
  state TEXT NOT NULL DEFAULT 'active',
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_station_seal_move ON station_seal(move_no);
CREATE INDEX IF NOT EXISTS idx_station_seal_voucher ON station_seal(voucher_no);
-- 拉绍德封交班 · 交接条（一次合格交班恰好一条；计数以本表正式行为准）
CREATE TABLE IF NOT EXISTS handover_slip(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  slip_no TEXT NOT NULL UNIQUE,
  move_no TEXT NOT NULL,
  voucher_no TEXT,
  shift TEXT,
  note TEXT,
  state TEXT NOT NULL DEFAULT 'formal',
  actor TEXT,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_handover_slip_move ON handover_slip(move_no);
-- 交班意图审计账册：每次写口尝试（committed/rejected/intent/promoted/archived）都留痕
CREATE TABLE IF NOT EXISTS handover_attempt(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  attempt_no TEXT UNIQUE,
  move_no TEXT NOT NULL,
  voucher_no TEXT,
  actor TEXT,
  result TEXT NOT NULL,
  reason TEXT,
  missing_sides TEXT,
  seals_json TEXT,
  slip_json TEXT,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_handover_attempt_move ON handover_attempt(move_no);
-- 交班独立凭证：intent=意图残件 / formal=升正正式 / archived=沉入只读归档层
CREATE TABLE IF NOT EXISTS handover_voucher(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  voucher_no TEXT UNIQUE NOT NULL,
  move_no TEXT NOT NULL,
  slip_no TEXT,
  shift TEXT,
  seal_sides TEXT,
  seal_count INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'intent',
  completeness TEXT NOT NULL DEFAULT 'incomplete',
  reject_reason TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT,
  promoted_at TEXT
);
-- 争用硬闸：同一号牌至多一路 formal 凭证（双会话并发抢写时唯一索引兜底）
CREATE UNIQUE INDEX IF NOT EXISTS ux_handover_voucher_formal_move
  ON handover_voucher(move_no) WHERE state='formal';
CREATE INDEX IF NOT EXISTS idx_handover_voucher_move ON handover_voucher(move_no);
-- 残交班只读归档层（只追加，服务层不提供改/删口）
CREATE TABLE IF NOT EXISTS handover_archive(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  voucher_no TEXT,
  move_no TEXT,
  slip_no TEXT,
  state TEXT,
  reason TEXT,
  payload_json TEXT,
  actor TEXT,
  archived_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_handover_archive_move ON handover_archive(move_no);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """旧库补列：交班态/拒因钉在机芯入台主行详情上。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(movement_in)").fetchall()}
    if "handover_state" not in cols:
        conn.execute(
            "ALTER TABLE movement_in ADD COLUMN handover_state TEXT NOT NULL DEFAULT '未交班'"
        )
    if "handover_reason" not in cols:
        conn.execute("ALTER TABLE movement_in ADD COLUMN handover_reason TEXT")


def ensure_db() -> None:
    with connect() as conn:
        # 整份 DDL 放一个事务：新鲜临时库上避免逐条 CREATE 各自提交刷盘
        conn.executescript("BEGIN;\n" + SCHEMA + "\nCOMMIT;")
        _migrate(conn)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()

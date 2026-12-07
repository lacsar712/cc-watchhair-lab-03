# -*- coding: utf-8 -*-
"""watchhair-03 拉绍德封交班 · 测试共享夹具。

每个用例拿到独立临时库（WATCHHAIR_DATA 指向 tmp_path），并把 backend 加入
sys.path，使三个 handoff 测试文件在任意启动目录下都能直接导入后端模块。
"""
from __future__ import annotations

import json
import sys
from importlib import import_module
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


class WH:
    """测试把手：直接调服务层，或经 http_core.handle 走完整写口/鉴权/路由。"""

    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        import db

        self.db = db
        db.DATA = tmp_path
        db.DB_PATH = tmp_path / "watchhair.sqlite3"
        db.ensure_db()
        import auth

        auth.ensure_users()
        self.auth = auth
        self.http_core = import_module("http_core")

    # ---- 模块快捷方式 ----
    def mod(self, name: str):
        return import_module(name)

    @property
    def movements(self):
        return import_module("services.movements_svc")

    @property
    def hairs(self):
        return import_module("services.hairs_svc")

    @property
    def gate(self):
        return import_module("services.hair_gate")

    # ---- 会话 ----
    def login(self, username: str = "dispatcher", password: str = "watchhair") -> str:
        token = self.auth.login(username, password)
        assert token, "登录失败：种子用户应为 dispatcher/observer + watchhair"
        return token

    def token(self, role: str = "dispatcher") -> str:
        return self.login(role if role in ("dispatcher", "observer") else "dispatcher")

    # ---- HTTP 全链路（进程内，等价 tornado 入口） ----
    def call(self, method: str, path: str, body=None, token: str | None = None,
             cookies: dict | None = None, headers: dict | None = None):
        h = dict(headers or {})
        if token:
            h["X-Watchhair-Token"] = token
        st, raw, ctype, _set_c, _del_c, _redir = self.http_core.handle(
            method, path, body or {}, cookies or {}, h
        )
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = {"_raw": raw.decode("utf-8", "replace")}
        return st, data

    # ---- 造数 ----
    def plate(self, move_no: str = "MOVE-T-1", status: str = "草稿", **extra):
        payload = {
            "move_no": move_no,
            "caliber": extra.pop("caliber", "CAL-LDS-01"),
            "qty": extra.pop("qty", 1),
            "status": status,
            "note": extra.pop("note", "fixture-入台主行"),
        }
        payload.update(extra)
        return self.movements.create_item(payload, "dispatcher")

    @staticmethod
    def side(side: str, seal_no: str | None = None, seal_code: str = "SEAL-CODE") -> dict:
        return {
            "side": side,
            "seal_no": seal_no if seal_no is not None else f"SEAL-{side.upper()}-{abs(hash(side)) % 10000}",
            "seal_code": seal_code,
        }

    def complete_seals(self, move_no: str):
        return [
            {"side": "left", "seal_no": f"SEAL-{move_no}-L", "seal_code": f"SC-{move_no}-L"},
            {"side": "right", "seal_no": f"SEAL-{move_no}-R", "seal_code": f"SC-{move_no}-R"},
        ]

    def handover_body(self, move_no: str, seals=None, slip=None, **over):
        body = {
            "move_no": move_no,
            "seals": self.complete_seals(move_no) if seals is None else seals,
            "slip": {
                "slip_no": f"JTB-{move_no}-1",
                "shift": "拉绍德封白班",
                "note": "交接条夹具",
            } if slip is None else slip,
        }
        body.update(over)
        return body

    # ---- 账实查询 ----
    def sql(self, sql: str, args=()):
        with self.db.connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def count(self, table: str, where: str = "", args=()) -> int:
        q = f"SELECT COUNT(*) AS c FROM {table}"
        if where:
            cond = where.strip()
            if cond[:5].upper() == "WHERE":
                cond = cond[5:].strip()
            q += f" WHERE {cond}"
        return self.sql(q, args)[0]["c"]


@pytest.fixture()
def wh(tmp_path, monkeypatch):
    monkeypatch.setenv("WATCHHAIR_DATA", str(tmp_path))
    monkeypatch.setenv("LAB_FRONTEND", str(FRONTEND))
    return WH(tmp_path)

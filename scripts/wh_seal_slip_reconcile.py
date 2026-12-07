#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""封印 / 交接条 / 凭证 / 主行 · 联查核对账实（watchhair-03）。

两种模式：
  HTTP（默认）：登录活服务，拉 /api/movements/reconcile 与 /api/gate/handover，
                逐号牌打印账实对照与三灯，mismatch 非 0 则退出 1。
  直连库：      --db /path/watchhair.sqlite3，用标准库 sqlite3 只读联查，
                不依赖服务与第三方包。

用法：
  python3 scripts/wh_seal_slip_reconcile.py --base http://127.0.0.1:14302
  python3 scripts/wh_seal_slip_reconcile.py --db /data/watchhair.sqlite3
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.error
import urllib.request

REQUIRED_SIDES = ("left", "right")
SIDE_LABEL = {"left": "左侧", "right": "右侧"}
SIDE_NORM = {
    "left": "left", "l": "left", "左": "left", "左侧": "left",
    "right": "right", "r": "right", "右": "right", "右侧": "right",
}


def norm_side(v) -> str | None:
    if v is None:
        return None
    return SIDE_NORM.get(str(v).strip()) or SIDE_NORM.get(str(v).strip().lower())


def http_get(base: str, path: str, token: str) -> tuple[int, dict]:
    req = urllib.request.Request(
        base.rstrip("/") + path,
        headers={"Accept": "application/json", "X-Watchhair-Token": token},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"_raw": raw}


def http_login(base: str, user: str, pw: str) -> str:
    body = json.dumps({"username": user, "password": pw}).encode()
    req = urllib.request.Request(
        base.rstrip("/") + "/api/login", data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())["token"]


def print_http(base: str, user: str, pw: str) -> int:
    token = http_login(base, user, pw)
    st, rec_resp = http_get(base, "/api/movements/reconcile", token)
    if st != 200:
        print(f"[FATAL] reconcile HTTP {st}: {rec_resp}")
        return 2
    rec = rec_resp["reconcile"]
    st2, board = http_get(base, "/api/gate/handover", token)
    lamps = board.get("lamps", {}) if st2 == 200 else {}

    print("=" * 96)
    print(f"封印交接条联查账实 · {rec.get('checked_at', '')}")
    print("-" * 96)
    hdr = f"{'号牌':<22}{'主行':<6}{'封印行':<7}{'条(正式)':<10}{'缺侧':<12}{'凭证态':<12}{'账实':<6}"
    print(hdr)
    bad = 0
    for p in rec["plates"]:
        missing = "/".join(p.get("missing_labels") or []) or "-"
        state = p.get("voucher_state") or ("无凭证" if p.get("main") else "无主行")
        ok = "相符" if p["consistent"] else "不符"
        if not p["consistent"]:
            bad += 1
        print(f"{p['move_no']:<22}{('有' if p['main'] else '无'):<6}"
              f"{p['seal_rows']:<7}{p['formal_slip_rows']:<10}{missing:<12}{state:<12}{ok:<6}")
        for issue in p.get("issues", []):
            print(f"    ✗ {issue}")
    print("-" * 96)
    s = rec["stats"]
    print(f"统计：号牌={s['movement_plates']} 封印行={s['station_seal_rows']} "
          f"交接条总={s['handover_slip_rows']}(正式={s['formal_slip_rows']}) "
          f"凭证 formal/intent/archived={s['voucher_formal']}/{s['voucher_intent']}/{s['voucher_archived']} "
          f"账册 committed/rejected={s['attempt_committed']}/{s['attempt_rejected']} "
          f"归档={s['archive_rows']} 已交班集合={s['handed_plates']}")
    print(f"孤儿交接条={rec.get('orphan_slips')} 孤儿封印={rec.get('orphan_seals')} "
          f"mismatch_count={rec['mismatch_count']}")
    if lamps:
        print("三灯：" + "  ".join(f"{k}={'绿' if v.get('ok') else '红'}({v.get('detail', '')[:48]})"
                                  for k, v in lamps.items()))
    print("=" * 96)
    if rec["mismatch_count"] != 0:
        print(f"[RED] 账实不符 {rec['mismatch_count']} 处")
        return 1
    print("[GREEN] 封印/交接条/凭证/主行账实相符（未交班号牌以红灯提示，不属账实不符）")
    return 0


def print_db(db_path: str) -> int:
    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        plates = [r[0] for r in conn.execute(
            "SELECT move_no FROM movement_in GROUP BY move_no ORDER BY MAX(id) DESC")]
        # 补齐只有工件的号牌
        for table in ("station_seal", "handover_slip", "handover_voucher"):
            for r in conn.execute(f"SELECT DISTINCT move_no FROM {table}"):
                if r[0] not in plates:
                    plates.append(r[0])
        print("=" * 96)
        print(f"封印交接条联查账实 · 直连只读库 {db_path}")
        print("-" * 96)
        mismatch = 0
        for mn in plates:
            m = conn.execute(
                "SELECT status, handover_state FROM movement_in WHERE move_no=? ORDER BY id DESC LIMIT 1",
                (mn,)).fetchone()
            v = conn.execute(
                "SELECT voucher_no, state FROM handover_voucher WHERE move_no=? ORDER BY id DESC LIMIT 1",
                (mn,)).fetchone()
            seal_n = conn.execute("SELECT COUNT(*) c FROM station_seal WHERE move_no=?", (mn,)).fetchone()["c"]
            slip_n = conn.execute(
                "SELECT COUNT(*) c FROM handover_slip WHERE move_no=? AND state='formal'", (mn,)
            ).fetchone()["c"]
            sides = set()
            if v and v["state"] == "formal":
                for r in conn.execute(
                    "SELECT DISTINCT side FROM station_seal WHERE voucher_no=? AND seal_no<>''",
                    (v["voucher_no"],)):
                    code = norm_side(r["side"])
                    if code:
                        sides.add(code)
            missing = [SIDE_LABEL[s] for s in REQUIRED_SIDES if s not in sides]
            issues = []
            if m is None:
                issues.append("有工件无主行")
            if v and v["state"] == "formal":
                if missing:
                    issues.append("正式凭证缺侧:" + "/".join(missing))
                if slip_n < 1:
                    issues.append("正式凭证无正式条")
            if issues:
                mismatch += 1
            state = v["state"] if v else "无凭证"
            print(f"{mn:<22} 主行={'有' if m else '无'} 封印行={seal_n:<3} 正式条={slip_n:<3} "
                  f"缺侧={'/'.join(missing) or '-':<8} 凭证={state:<10} {'不符:' + ';'.join(issues) if issues else '相符'}")
        orphans_slip = conn.execute(
            "SELECT COUNT(*) c FROM handover_slip h WHERE NOT EXISTS "
            "(SELECT 1 FROM handover_voucher v WHERE v.voucher_no=h.voucher_no)").fetchone()["c"]
        orphans_seal = conn.execute(
            "SELECT COUNT(*) c FROM station_seal s WHERE s.voucher_no IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM handover_voucher v WHERE v.voucher_no=s.voucher_no)").fetchone()["c"]
        print("-" * 96)
        print(f"孤儿交接条={orphans_slip} 孤儿封印={orphans_seal} 不符号牌={mismatch}")
        print("=" * 96)
        if mismatch or orphans_slip or orphans_seal:
            print("[RED] 账实不符")
            return 1
        print("[GREEN] 账实相符")
        return 0
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="封印交接条联查核对账实")
    ap.add_argument("--base", default="http://127.0.0.1:14302")
    ap.add_argument("--db", default="", help="直连 sqlite 库路径（提供后走只读直连模式）")
    ap.add_argument("--user", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    args = ap.parse_args()
    if args.db:
        return print_db(args.db)
    try:
        return print_http(args.base, args.user, args.password)
    except Exception as e:
        print(f"[FATAL] {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

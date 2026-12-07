#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉绍德封交班 · 双会话抢写脚本（watchhair-03）。

对活的 watchhair 服务做两件事并打印账实结论：

  1) missing-seal：夹具号牌交班时故意漏封印（seals=[]）。
     期望写口 400、拒因带“封印”、封印/交接条零行、详情徽不亮、三灯红。
     —— 这就是“夹具交班漏封印先挂红”的线上复现。

  2) race：同一号牌、两个独立登录会话（两套 cookie + 两个 token），
     Barrier 对齐后并发提交【齐套】交班（各自不同的交接条号/封印号）。
     期望恰好一路 200、另一路 400/409；正式凭证/交接条/封印各只一路。

用法：
  python3 scripts/wh_handoff_race.py --base http://127.0.0.1:14302
  python3 scripts/wh_handoff_race.py --base http://127.0.0.1:14300 --scenario race
退出码：全部断言通过 0，否则 1。仅用标准库，系统 python3 即可运行。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar


class Client:
    """一个会话：独立 CookieJar + 登录 token。"""

    def __init__(self, base: str, username: str, password: str):
        self.base = base.rstrip("/")
        self.username = username
        self.cookies = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        self.token = ""

    def request(self, method: str, path: str, payload: dict | None = None,
                token: str | None = None, timeout: int = 20):
        url = self.base + path
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        tok = token if token is not None else self.token
        if tok:
            headers["X-Watchhair-Token"] = tok
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw) if raw else {}
            except Exception:
                return e.code, {"_raw": raw}
        except Exception as e:  # 连接失败等
            return -1, {"_error": f"{type(e).__name__}: {e}"}

    def login(self) -> str:
        st, data = self.request("POST", "/api/login",
                                {"username": self.username, "password": "watchhair"})
        if st != 200 or not data.get("token"):
            raise RuntimeError(f"登录失败 {self.username}: status={st} data={data}")
        self.token = data["token"]
        return self.token


def stamp() -> str:
    return time.strftime("%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]


def make_plate(client: Client, move_no: str) -> None:
    st, data = client.request("POST", "/api/movements", {
        "move_no": move_no, "caliber": "CAL-LDS-RACE", "qty": 1,
        "status": "草稿", "note": "抢写脚本夹具主行",
    })
    assert st == 200, f"夹具主行创建失败 {move_no}: {st} {data}"


def complete_body(move_no: str, lane: int) -> dict:
    return {
        "move_no": move_no,
        "seals": [
            {"side": "left", "seal_no": f"SEAL-R{lane}-{move_no}-L", "seal_code": f"SC{lane}L"},
            {"side": "right", "seal_no": f"SEAL-R{lane}-{move_no}-R", "seal_code": f"SC{lane}R"},
        ],
        "slip": {"slip_no": f"JTB-RACE-{lane}-{move_no}", "shift": f"拉绍德封抢写班-{lane}"},
    }


def scenario_missing_seal(base: str) -> list[str]:
    print("\n=== 场景 1：夹具交班漏封印（应挂红、整笔拒） ===")
    c = Client(base, "dispatcher", "watchhair")
    c.login()
    plate = f"MOVE-SCRIPT-NOSEAL-{stamp()}"
    make_plate(c, plate)

    st, data = c.request("POST", "/api/movements/handover",
                         {"move_no": plate, "seals": [],
                          "slip": {"slip_no": f"JTB-NOSEAL-{plate}", "shift": "白班"}})
    print(f"  POST handover(seals=[]) -> HTTP {st} error={data.get('error')}")
    assert st == 400, f"漏封印必须 400，实际 {st}"
    assert "封印" in str(data.get("error")), "拒因必须点名封印"

    st, detail_resp = c.request("GET", f"/api/movements/handover?move_no={plate}")
    assert st == 200, detail_resp
    d = detail_resp["detail"]
    print(f"  详情徽: lit={d['badge']['lit']} state={d['badge']['state']} label={d['badge']['label']}")
    print(f"  拒因钉详情: {d['rejection']['reason'] if d.get('rejection') else None}")
    assert d["badge"]["lit"] is False
    assert d["rejection"] and "封印" in d["rejection"]["reason"]

    st, appx = c.request("GET", f"/api/movements/seals?move_no={plate}")
    row = appx["appendix"]["plates"][0]
    print(f"  封印附页: 已落行={len(row['seals'])} 缺侧={row['missing_labels']} source={row['missing_source']}")
    assert row["seals"] == [] and set(row["missing_sides"]) == {"left", "right"}

    st, rec = c.request("GET", "/api/movements/reconcile")
    r = rec["reconcile"]
    prow = next(p for p in r["plates"] if p["move_no"] == plate)
    print(f"  联查: seal_rows={prow['seal_rows']} slip_rows={prow['slip_rows']} "
          f"consistent={prow['consistent']} issues={prow['issues']}")
    assert prow["seal_rows"] == 0 and prow["slip_rows"] == 0 and prow["consistent"]

    st, board = c.request("GET", f"/api/gate/handover?ref={plate}")
    lamps = board["lamps"]
    print("  三灯:", {k: v["ok"] for k, v in lamps.items()})
    assert all(v["ok"] is False for v in lamps.values())
    print("  [PASS] 漏封印正确挂红：计数不涨、零行、拒因入详情、三灯红")
    return [plate]


def scenario_race(base: str) -> list[str]:
    print("\n=== 场景 2：同号牌双会话并发双交班（应只一路） ===")
    plate = f"MOVE-SCRIPT-RACE-{stamp()}"
    setup = Client(base, "dispatcher", "watchhair")
    setup.login()
    make_plate(setup, plate)

    s1 = Client(base, "dispatcher", "watchhair")
    s2 = Client(base, "dispatcher", "watchhair")
    t1 = s1.login()
    t2 = s2.login()
    print(f"  双会话已登录: sessionA={t1[:8]}… sessionB={t2[:8]}…（独立 CookieJar）")

    barrier = threading.Barrier(2)
    results: list[dict] = []
    lock = threading.Lock()

    def fire(session: Client, lane: int):
        barrier.wait(timeout=20)
        st, data = session.request("POST", "/api/movements/handover",
                                   complete_body(plate, lane), token=session.token)
        with lock:
            results.append({"lane": lane, "status": st, "data": data})

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(fire, s1, 0), pool.submit(fire, s2, 1)]
        for f in futs:
            f.result(timeout=60)

    for r in sorted(results, key=lambda x: x["lane"]):
        print(f"  lane{r['lane']} -> HTTP {r['status']} "
              f"{'ok=' + str(r['data'].get('ok')) if r['status'] == 200 else 'error=' + str(r['data'].get('error'))}")

    ok = [r for r in results if r["status"] == 200]
    rejected = [r for r in results if r["status"] in (400, 409)]
    assert len(ok) == 1, f"应恰好一路 200，实际 {results}"
    assert len(rejected) == 1, f"应恰好一路 400/409，实际 {results}"
    err = str(rejected[0]["data"].get("error", ""))
    assert any(k in err for k in ("交班", "重复", "一路", "冲突", "唯一")), err

    c = Client(base, "dispatcher", "watchhair")
    c.login()
    st, detail_resp = c.request("GET", f"/api/movements/handover?move_no={plate}")
    d = detail_resp["detail"]
    print(f"  胜者详情: badge={d['badge']['state']} voucher={d['voucher']['voucher_no']} "
          f"seals={len(d['seals'])} slips={len(d['slips'])}")
    assert st == 200 and d["badge"]["lit"] is True
    assert len(d["seals"]) == 2 and len(d["slips"]) == 1
    assert d["voucher"]["state"] == "formal"

    st, rec = c.request("GET", "/api/movements/reconcile")
    prow = next(p for p in rec["reconcile"]["plates"] if p["move_no"] == plate)
    print(f"  联查: seal_rows={prow['seal_rows']} formal_slip={prow['formal_slip_rows']} "
          f"voucher={prow['voucher_state']} consistent={prow['consistent']}")
    assert prow["seal_rows"] == 2 and prow["formal_slip_rows"] == 1 and prow["consistent"]

    st, board = c.request("GET", f"/api/gate/handover?ref={plate}")
    print("  三灯:", {k: v["ok"] for k, v in board["lamps"].items()})
    assert board["all_green"] is True, board["lamps"]
    print("  [PASS] 争用只一路：一胜一拒，正式凭证/封印/交接条各 1/2/1，三灯全绿")
    return [plate]


def main() -> int:
    ap = argparse.ArgumentParser(description="拉绍德封交班抢写/漏封印挂红脚本")
    ap.add_argument("--base", default="http://127.0.0.1:14302",
                     help="服务基址（默认 http://127.0.0.1:14302）")
    ap.add_argument("--scenario", choices=["both", "missing-seal", "race"], default="both")
    args = ap.parse_args()

    # 先探活
    probe = Client(args.base, "dispatcher", "watchhair")
    st, _ = probe.request("GET", "/api/me")
    if st == -1:
        print(f"[FATAL] 连不上 {args.base}：请先启动服务（WATCHHAIR_PORT=14302 python backend/main.py）")
        return 2
    print(f"拉绍德封交班抢写脚本 · base={args.base} · 探活 /api/me -> {st}")
    try:
        plates: list[str] = []
        if args.scenario in ("both", "missing-seal"):
            plates += scenario_missing_seal(args.base)
        if args.scenario in ("both", "race"):
            plates += scenario_race(args.base)
    except AssertionError as e:
        print(f"\n[RED] 脚本断言失败：{e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"\n[ERROR] {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    print(f"\n=== 全部脚本断言通过（号牌：{', '.join(plates)}）===")
    return 0


if __name__ == "__main__":
    sys.exit(main())

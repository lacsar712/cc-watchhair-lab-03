#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""乙案线上全流程脚本（watchhair-03）：意图入账册/物化凭证 -> 残件升正被拒 ->
只读归档 -> 齐套意图升正 -> hairs 改读已交班集合 -> 三灯绿。

纯标准库，系统 python3 可跑：
  python3 scripts/wh_beta_flow.py --base http://127.0.0.1:14302
退出码：全部断言通过 0，断言失败 1，连不上/异常 2。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid


class Client:
    def __init__(self, base: str, user: str = "dispatcher", pw: str = "watchhair"):
        self.base = base.rstrip("/")
        self.token = ""
        self.user = user
        self.pw = pw

    def req(self, method: str, path: str, payload: dict | None = None):
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if self.token:
            headers["X-Watchhair-Token"] = self.token
        r = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw) if raw else {}
            except Exception:
                return e.code, {"_raw": raw}
        except Exception as e:
            return -1, {"_error": f"{type(e).__name__}: {e}"}

    def login(self):
        st, d = self.req("POST", "/api/login", {"username": self.user, "password": self.pw})
        assert st == 200 and d.get("token"), f"登录失败 {self.user}: {st} {d}"
        self.token = d["token"]


def stamp():
    return time.strftime("%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]


def make_plate(c: Client, mn: str):
    st, d = c.req("POST", "/api/movements", {"move_no": mn, "caliber": "CAL-BETA", "qty": 1,
                                             "status": "草稿", "note": "乙案脚本主行"})
    assert st == 200, f"建主行失败 {mn}: {st} {d}"


def detail(c: Client, mn: str):
    st, d = c.req("GET", "/api/movements/handover?move_no=" + mn)
    assert st == 200, d
    return d["detail"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:14302")
    args = ap.parse_args()
    c = Client(args.base)
    probe = Client(args.base)
    st, _ = probe.req("GET", "/api/me")
    if st == -1:
        print(f"[FATAL] 连不上 {args.base}")
        return 2
    c.login()
    print(f"乙案线上流程 · base={args.base}")

    # ---------- A. 残意图：只落左侧封印 + 条（班次触发自动条号） ----------
    a = f"MOVE-SCRIPT-BETA-RES-{stamp()}"
    make_plate(c, a)
    st, intent = c.req("POST", "/api/movements/handover/intent", {
        "move_no": a,
        "seals": [{"side": "left", "seal_no": f"SEAL-BETA-A-{a}-L"}],
        "slip": {"shift": "拉绍德封乙案残件班"},
    })
    print(f"\n[A 残意图] POST intent -> {st} complete={intent.get('complete')} missing={intent.get('missing_sides')}")
    assert st == 200 and intent["ok"] is True
    assert intent["complete"] is False and intent["missing_sides"] == ["right"]
    vno_a = intent["voucher"]["voucher_no"]

    d = detail(c, a)
    print(f"  正式表未动：movement.status={d['movement']['status']} handover_state={d['movement']['handover_state']}；"
          f"badge={d['badge']['label']} voucher={d['voucher']['state']}")
    assert d["movement"]["status"] == "草稿" and d["movement"]["handover_state"] == "未交班"
    assert d["badge"]["state"] == "intent"

    st, sel = c.req("GET", "/api/hairs/selectable")
    handed = sel["handed"]
    print(f"  hairs 已交班集合不含残件：{a in handed}（集合 {len(handed)} 个）")
    assert a not in handed

    st, prom = c.req("POST", "/api/movements/handover/promote", {"voucher_no": vno_a})
    print(f"  残件升正 -> HTTP {st} error={prom.get('error')}")
    assert st == 400 and "缺" in str(prom.get("error")) and "右" in str(prom.get("error"))

    d = detail(c, a)
    assert d["badge"]["state"] == "intent" and d["rejection"] and "右" in d["rejection"]["reason"]
    print(f"  升正被拒后拒因钉详情：{d['rejection']['reason']}")

    st, arch = c.req("POST", "/api/movements/handover/archive", {"voucher_no": vno_a})
    print(f"  归档 -> HTTP {st} count={arch.get('count')} archived={arch.get('archived')}")
    assert st == 200 and vno_a in (arch.get("archived") or [])

    st, alist = c.req("GET", "/api/movements/archive?limit=100")
    assert any(x["voucher_no"] == vno_a for x in alist["items"]), "归档层应能读到该凭证快照"
    d = detail(c, a)
    print(f"  归档后 badge={d['badge']['label']} voucher={d['voucher']['state']}")
    assert d["badge"]["state"] == "archived" and d["badge"]["lit"] is False

    st, prom2 = c.req("POST", "/api/movements/handover/promote", {"voucher_no": vno_a})
    print(f"  归档凭证再升正 -> HTTP {prom2} error={prom2.get('error')}")
    assert st == 400 and "归档" in str(prom2.get("error"))
    st, sel = c.req("GET", "/api/hairs/selectable")
    assert a not in sel["handed"]
    print("  [PASS] 残交班只在意图/归档层，hairs 始终读不到，归档只读不可升正")

    # ---------- B. 齐套意图 -> 升正 -> hairs 放行 -> 三灯绿 ----------
    b = f"MOVE-SCRIPT-BETA-OK-{stamp()}"
    make_plate(c, b)
    st, intent_b = c.req("POST", "/api/movements/handover/intent", {
        "move_no": b,
        "seals": [
            {"side": "left", "seal_no": f"SEAL-BETA-B-{b}-L"},
            {"side": "right", "seal_no": f"SEAL-BETA-B-{b}-R"},
        ],
        "slip": {"slip_no": f"JTB-BETA-B-{b}", "shift": "拉绍德封乙案齐套班"},
    })
    assert st == 200 and intent_b["complete"] is True, intent_b
    vno_b = intent_b["voucher"]["voucher_no"]
    print(f"\n[B 齐套意图] voucher={vno_b} complete=True；正式表仍为草稿")
    assert detail(c, b)["movement"]["status"] == "草稿"

    st, prom_b = c.req("POST", "/api/movements/handover/promote", {"voucher_no": vno_b})
    print(f"  升正 -> HTTP {st} message={prom_b.get('message')}")
    assert st == 200 and prom_b.get("ok") is True

    d = detail(c, b)
    assert d["badge"]["lit"] is True and d["badge"]["state"] == "formal"
    assert len(d["seals"]) == 2 and d["counts"]["formal_slip_rows"] == 1
    assert d["movement"]["status"] == "正式" and d["movement"]["handover_state"] == "formal"
    print(f"  升正后：徽亮={d['badge']['label']} 主行={d['movement']['status']}/{d['movement']['handover_state']} "
          f"seals={len(d['seals'])} formal_slip={d['counts']['formal_slip_rows']}")

    st, sel = c.req("GET", "/api/hairs/selectable")
    pick = next((x for x in sel["items"] if x["move_no"] == b), None)
    assert pick is not None, "升正后 hairs 必须把该号牌刷成可选配"
    assert pick["handover"]["voucher_no"] == vno_b
    print(f"  hairs 可选配候选含 {b}：handover={pick['handover']}")

    st, board = c.req("GET", "/api/gate/handover?ref=" + b)
    assert st == 200 and board["all_green"] is True, board.get("lamps")
    print("  三灯：", {k: v["ok"] for k, v in board["lamps"].items()})

    st, rec = c.req("GET", "/api/movements/reconcile")
    prow = next(p for p in rec["reconcile"]["plates"] if p["move_no"] == b)
    assert prow["consistent"] and prow["seal_rows"] == 2 and prow["formal_slip_rows"] == 1
    print(f"  联查 {b}: consistent={prow['consistent']} mismatch_count={rec['reconcile']['mismatch_count']}")
    print("\n[PASS] 乙案全流程：意图不动正式表 → 残件拒升/归档只读 → 齐套升正后 hairs 放行、三灯绿、账实相符")
    print(f"=== 乙案线上断言全部通过（残件 {a} / 齐套 {b}）===")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print(f"\n[RED] 乙案脚本断言失败：{e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"\n[ERROR] {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)

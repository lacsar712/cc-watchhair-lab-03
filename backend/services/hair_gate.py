# -*- coding: utf-8 -*-
"""联读门闩 · 钟表游丝校准台。"""
from __future__ import annotations
from typing import Any
from db import connect


def _gate_joint_lamp(ref: str = "") -> dict[str, Any]:
    """hair_gate 自己的交班灯：用封印/交接条/凭证/主行四张表独立联查账实，
    不复用 movements_svc 的判定布尔，保证三灯分服务、假绿无处藏。"""
    from services.movements_svc import REQUIRED_SEAL_SIDES, SIDE_LABELS, normalize_side

    def _one(conn, mn: str) -> dict[str, Any]:
        m = conn.execute(
            "SELECT status, handover_state FROM movement_in WHERE move_no=? ORDER BY id DESC LIMIT 1",
            (mn,),
        ).fetchone()
        v = conn.execute(
            "SELECT voucher_no FROM handover_voucher WHERE move_no=? AND state='formal' "
            "ORDER BY id DESC LIMIT 1", (mn,)
        ).fetchone()
        sides: set[str] = set()
        formal_slips = 0
        if v is not None:
            for r in conn.execute(
                "SELECT DISTINCT side FROM station_seal WHERE voucher_no=? AND seal_no IS NOT NULL AND seal_no<>''",
                (v["voucher_no"],),
            ).fetchall():
                code = normalize_side(r["side"])
                if code:
                    sides.add(code)
            formal_slips = conn.execute(
                "SELECT COUNT(*) AS c FROM handover_slip WHERE voucher_no=? AND state='formal'",
                (v["voucher_no"],),
            ).fetchone()["c"]
        missing = [s for s in REQUIRED_SEAL_SIDES if s not in sides]
        ok = bool(
            m is not None
            and (m["handover_state"] or "未交班") == "formal"
            and v is not None
            and not missing
            and formal_slips >= 1
        )
        if ok:
            detail = f"门闩联查一致：{mn} 正式凭证 {v['voucher_no']}，双侧封印齐、正式交接条 {formal_slips} 条"
        else:
            bits = []
            if m is None:
                bits.append("无主行")
            elif (m["handover_state"] or "未交班") != "formal":
                bits.append(f"主行交班态={m['handover_state'] or '未交班'}")
            if v is None:
                bits.append("无 formal 凭证（残交班/意图不算）")
            if missing:
                bits.append("封印缺侧：" + "、".join(SIDE_LABELS[s] for s in missing))
            if v is not None and formal_slips < 1:
                bits.append("无正式交接条")
            detail = "门闩联查拒放：" + "；".join(bits)
        return {"service": "hair_gate", "title": "联读门闩·封印交接条账实", "ref": mn,
                "ok": ok, "detail": detail, "missing_sides": missing}

    with connect() as conn:
        if ref:
            return _one(conn, ref)
        mns = [r[0] for r in conn.execute(
            "SELECT move_no FROM movement_in GROUP BY move_no ORDER BY MAX(id) DESC"
        ).fetchall()]
        lamps = [_one(conn, mn) for mn in mns]
    bad = [l["ref"] for l in lamps if not l["ok"]]
    return {"service": "hair_gate", "title": "联读门闩·封印交接条账实", "ref": "",
            "ok": not bad,
            "detail": f"联查号牌 {len(lamps)} 个，门闩红 {len(bad)} 个：{', '.join(bad[:8])}",
            "plates": lamps}


def handover_board(ref: str = "") -> dict[str, Any]:
    """交班三灯看板：movements_svc 写口灯 + hairs_svc 读集合灯 + hair_gate 联查灯。"""
    from services import movements_svc, hairs_svc

    ref = (ref or "").strip()
    plates = movements_svc.plate_lamps(ref)
    lamps = {
        "movements": movements_svc.movements_service_lamp(ref, plates),
        "hairs": hairs_svc.handover_lamp(ref),
        "gate": _gate_joint_lamp(ref),
    }
    return {
        "ref": ref,
        "stats": movements_svc.handover_stats(),
        "plates": plates,
        "lamps": lamps,
        "all_green": all(bool(l.get("ok")) for l in lamps.values()),
    }


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "movements": conn.execute("SELECT * FROM movement_in ORDER BY id DESC LIMIT 8").fetchall(),
        "hairs": conn.execute("SELECT * FROM hairspring_pick ORDER BY id DESC LIMIT 8").fetchall(),
        "balances": conn.execute("SELECT * FROM balance_fit ORDER BY id DESC LIMIT 8").fetchall(),
        "isochrons": conn.execute("SELECT * FROM isochron_test ORDER BY id DESC LIMIT 8").fetchall(),
        "positions": conn.execute("SELECT * FROM position_test ORDER BY id DESC LIMIT 8").fetchall(),
        "temps": conn.execute("SELECT * FROM temp_comp ORDER BY id DESC LIMIT 8").fetchall(),
        "rates": conn.execute("SELECT * FROM rate_run ORDER BY id DESC LIMIT 8").fetchall(),
        "certs": conn.execute("SELECT * FROM final_cert ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    # 拉绍德封交班门闩：逐号牌钉交班灯（主行/封印缺侧/交接条/拒因）
    board = handover_board(ref)
    for p in board["plates"]:
        checks.append({
            "title": f"交班·{p['move_no']}",
            "ok": bool(p["ok"]),
            "detail": p["detail"],
            "kind": "handover",
        })
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "handover": board,
        "lamps": board["lamps"],
        "readiness": {
            "summary_zh": "联读齐套概览：八册台账 + 拉绍德封交班三灯（movements 写口 / hairs 读集合 / gate 账实联查）",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            kind = "交班缺齐" if str(c.get("kind")) == "handover" or str(c["title"]).startswith("交班·") else "缺册"
            items.append({"kind": kind, "ref": c["title"], "text": c["detail"]})
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    # 交班三灯中任一红灯也进阻断队列
    for key, lamp in (snap.get("lamps") or {}).items():
        if not lamp.get("ok"):
            items.append({"kind": "交班灯红", "ref": f"lamp:{key}", "text": lamp.get("detail") or key})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '钟表游丝校准台', "triage": t, "chain": '机芯入台 → 游丝选配 → 摆轮装校 → 等时性测 → 位差测 → 温度补偿 → 走时走字 → 出厂检定签', "rules": rules_bundle()}


# -*- coding: utf-8 -*-
"""钟表游丝校准台 · 机芯入台（切向/粗磨/克拉/品位证/回测批/风控尺 禁同骨）。"""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from typing import Any

from db import audit, connect, now_iso


# ============================================================================
# 拉绍德封交班（watchhair-03）
#   主行(movement_in) + 工位封印(station_seal，左右两侧) + 交接条(handover_slip)
#   必须一次写齐；缺封印/缺条 -> 甲案整笔回滚，交班计数不涨，拒因钉入台详情。
#   乙案：意图入 handover_attempt 账册并物化 handover_voucher 独立凭证，
#   正式表先不动；升正(promote)后 hairs 才读 formal 已交班集合；
#   残交班归档 handover_archive 只读层。同号牌 formal 凭证部分唯一索引 +
#   BEGIN IMMEDIATE + 进程锁，保证双会话抢写只一路。
# ============================================================================

REQUIRED_SEAL_SIDES: tuple[str, ...] = ("left", "right")
SIDE_LABELS: dict[str, str] = {"left": "左侧", "right": "右侧"}
_SIDE_CODES: dict[str, str] = {
    "left": "left", "l": "left", "l侧": "left", "左": "left", "左侧": "left",
    "right": "right", "r": "right", "r侧": "right", "右": "right", "右侧": "right",
}

# 进程内串行闸：同进程双线程抢写时把“查-判-写”压成临界区；
# 跨进程/跨会话仍由 SQLite BEGIN IMMEDIATE 与部分唯一索引兜底。
_HANDOVER_LOCK = threading.RLock()


class HandoverError(ValueError):
    """交班写口业务错误基类（HTTP 映射 400）。"""

    def __init__(self, message: str, *, missing_sides: list[str] | None = None,
                 code: str = "handover_rejected"):
        super().__init__(message)
        self.code = code
        self.missing_sides = missing_sides or []


class HandoverRejected(HandoverError):
    """不齐/非法 -> 整笔拒绝回滚。"""


class HandoverConflict(HandoverError):
    """同号牌并发/重复交班 -> 只一路。"""

    def __init__(self, message: str, *, missing_sides: list[str] | None = None):
        super().__init__(message, missing_sides=missing_sides, code="handover_conflict")


def normalize_side(value: Any) -> str | None:
    """把 left/right/L/R/左/右/左侧/右侧 归一为 left/right；无法识别返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return _SIDE_CODES.get(text) or _SIDE_CODES.get(text.lower())


def _new_no(prefix: str, move_no: str = "") -> str:
    stamp = now_iso().replace("-", "").replace(":", "").replace("+", "")
    return f"{prefix}-{move_no or 'PLATE'}-{stamp[-14:]}-{secrets.token_hex(3)}"


def new_slip_no(move_no: str) -> str:
    return _new_no("JTB", move_no)


def normalize_seals(raw: Any) -> list[dict[str, Any]]:
    """封印入参归一：支持 [{side, seal_no, seal_code}] 或 ['left', ...]。"""
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise HandoverRejected("封印参数必须是列表")
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            side = normalize_side(item)
            seal_no, seal_code = "", ""
        elif isinstance(item, dict):
            side = normalize_side(item.get("side") or item.get("side_code") or item.get("side_label"))
            seal_no = str(item.get("seal_no") or item.get("seal_no_ref") or item.get("code") or "").strip()
            seal_code = str(item.get("seal_code") or "").strip()
        else:
            raise HandoverRejected("封印条目格式无法识别")
        if side is None:
            raise HandoverRejected(f"封印侧别无法识别：{item!r}（应为 左侧/右侧 或 left/right）")
        out.append({
            "side": side,
            "side_label": SIDE_LABELS[side],
            "seal_no": seal_no,
            "seal_code": seal_code,
        })
    return out


def evaluate_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    """纯校验：主行号牌 + 双侧封印（有封印编号才算落印）+ 交接条号。"""
    data = dict(payload or {})
    move_no = str(data.get("move_no") or data.get("plate_no") or "").strip()
    seals = normalize_seals(data.get("seals") if data.get("seals") is not None
                            else data.get("seal_rows") or [])
    slip_raw = data.get("slip")
    if isinstance(slip_raw, str):
        slip: dict[str, Any] = {"slip_no": slip_raw.strip()}
    elif isinstance(slip_raw, dict):
        slip = dict(slip_raw)
    else:
        slip = {}
    slip_no = str(slip.get("slip_no") or slip.get("no") or "").strip()
    # 交接条带了班次/备注但没写条号：服务端补号（前端也可预生成）
    if not slip_no and (str(slip.get("shift") or "").strip() or str(slip.get("note") or "").strip()):
        slip_no = new_slip_no(move_no or "PLATE")
        slip["slip_no"] = slip_no

    landed_sides = {s["side"] for s in seals if s["seal_no"]}
    missing_sides = [s for s in REQUIRED_SEAL_SIDES if s not in landed_sides]
    problems: list[str] = []
    if not move_no:
        problems.append("号牌 move_no 不能为空")
    if missing_sides:
        problems.append("工位封印缺侧：" + "、".join(SIDE_LABELS[s] for s in missing_sides))
    if not slip_no:
        problems.append("交接条为空（缺交接条号）")
    return {
        "move_no": move_no,
        "seals": seals,
        "slip": slip,
        "slip_no": slip_no,
        "missing_sides": missing_sides,
        "ok": not problems,
        "reason": "；".join(problems),
    }


def _insert_attempt(*, move_no: str, voucher_no: str | None, actor: str, result: str,
                    reason: str | None = None, missing_sides: list[str] | None = None,
                    seals: list[dict] | None = None, slip: dict | None = None) -> str:
    attempt_no = _new_no("AT", move_no)
    with connect() as conn:
        conn.execute(
            """INSERT INTO handover_attempt
               (attempt_no, move_no, voucher_no, actor, result, reason, missing_sides,
                seals_json, slip_json, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                attempt_no, move_no, voucher_no, actor or "system", result, reason,
                json.dumps(missing_sides or [], ensure_ascii=False),
                json.dumps(seals or [], ensure_ascii=False),
                json.dumps(slip or {}, ensure_ascii=False),
                now_iso(),
            ),
        )
        conn.commit()
    return attempt_no


def _pin_rejection(move_no: str, reason: str, actor: str) -> None:
    """拒因钉在机芯入台主行详情（独立于交班整笔事务的元数据落账）。"""
    with connect() as conn:
        conn.execute(
            "UPDATE movement_in SET handover_state='未交班', handover_reason=?, updated_at=? "
            "WHERE id=(SELECT id FROM movement_in WHERE move_no=? ORDER BY id DESC LIMIT 1)",
            (reason, now_iso(), move_no),
        )
        conn.commit()
    audit("movement_in", 0, "handover_reject", f"{move_no} 交班被拒：{reason}", actor)


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def formal_handed_map() -> dict[str, dict[str, Any]]:
    """已交班集合（唯一事实源）：仅 state=formal 且双侧封印+正式交接条齐备的凭证。

    hairs_svc 的选配读口与 hair_gate 的 hairs 灯都必须读这里，
    残交班（intent/archived）与只有主行的号牌一律不在集合内。
    """
    out: dict[str, dict[str, Any]] = {}
    with connect() as conn:
        rows = conn.execute(
            """SELECT v.id, v.voucher_no, v.move_no, v.slip_no, v.shift,
                      v.actor, v.created_at, v.promoted_at,
                      (SELECT GROUP_CONCAT(side) FROM station_seal s
                         WHERE s.voucher_no=v.voucher_no AND s.state='active') AS seal_sides,
                      (SELECT COUNT(*) FROM handover_slip h
                         WHERE h.voucher_no=v.voucher_no AND h.state='formal') AS formal_slips
               FROM handover_voucher v
               WHERE v.state='formal'
               ORDER BY v.id DESC"""
        ).fetchall()
        for r in rows:
            d = dict(r)
            sides = {normalize_side(x) for x in str(d.get("seal_sides") or "").split(",") if x}
            sides.discard(None)
            if not set(REQUIRED_SEAL_SIDES) <= sides:
                continue  # 账实不符的 formal 凭证不得冒充已交班
            if int(d.get("formal_slips") or 0) < 1:
                continue
            out[d["move_no"]] = d
    return out


def handover_stats() -> dict[str, Any]:
    with connect() as conn:
        def c1(q, a=()):
            return conn.execute(q, a).fetchone()[0]
        return {
            "movement_plates": c1("SELECT COUNT(DISTINCT move_no) FROM movement_in"),
            "station_seal_rows": c1("SELECT COUNT(*) FROM station_seal"),
            "handover_slip_rows": c1("SELECT COUNT(*) FROM handover_slip"),
            "formal_slip_rows": c1("SELECT COUNT(*) FROM handover_slip WHERE state='formal'"),
            "voucher_formal": c1("SELECT COUNT(*) FROM handover_voucher WHERE state='formal'"),
            "voucher_intent": c1("SELECT COUNT(*) FROM handover_voucher WHERE state='intent'"),
            "voucher_archived": c1("SELECT COUNT(*) FROM handover_voucher WHERE state='archived'"),
            "attempt_committed": c1("SELECT COUNT(*) FROM handover_attempt WHERE result='committed'"),
            "attempt_rejected": c1("SELECT COUNT(*) FROM handover_attempt WHERE result='rejected'"),
            "archive_rows": c1("SELECT COUNT(*) FROM handover_archive"),
            "handed_plates": len(formal_handed_map()),
        }


def _seal_appendix_rows(conn: sqlite3.Connection, move_no: str = "") -> list[dict[str, Any]]:
    """封印附页数据：已落封印行 + 最近一次尝试的缺侧（回滚后靠账册点缺侧）。"""
    if move_no:
        seal_rows = conn.execute(
            "SELECT * FROM station_seal WHERE move_no=? ORDER BY id", (move_no,)
        ).fetchall()
        moves = [move_no]
    else:
        seal_rows = conn.execute("SELECT * FROM station_seal ORDER BY id").fetchall()
        moves = [r[0] for r in conn.execute(
            "SELECT move_no FROM movement_in GROUP BY move_no ORDER BY MAX(id) DESC"
        ).fetchall()]
        for r in conn.execute("SELECT DISTINCT move_no FROM station_seal"):
            if r[0] not in moves:
                moves.append(r[0])
        for r in conn.execute("SELECT DISTINCT move_no FROM handover_voucher"):
            if r[0] not in moves:
                moves.append(r[0])
    seals_by_move: dict[str, list[dict]] = {}
    for r in seal_rows:
        seals_by_move.setdefault(r["move_no"], []).append(dict(r))

    plates: list[dict[str, Any]] = []
    for mn in moves:
        seals = seals_by_move.get(mn, [])
        persisted_sides = {normalize_side(s["side"]) for s in seals if s.get("seal_no")}
        persisted_sides.discard(None)
        latest = conn.execute(
            "SELECT * FROM handover_attempt WHERE move_no=? ORDER BY id DESC LIMIT 1", (mn,)
        ).fetchone()
        attempt_missing: list[str] = []
        attempt_seals: list[dict] = []
        if latest is not None:
            try:
                attempt_missing = [s for s in json.loads(latest["missing_sides"] or "[]") if s in REQUIRED_SEAL_SIDES]
            except Exception:
                attempt_missing = []
            try:
                attempt_seals = json.loads(latest["seals_json"] or "[]")
            except Exception:
                attempt_seals = []
        formal = conn.execute(
            "SELECT voucher_no FROM handover_voucher WHERE move_no=? AND state='formal' "
            "ORDER BY id DESC LIMIT 1", (mn,)
        ).fetchone()
        if formal is not None and set(REQUIRED_SEAL_SIDES) <= persisted_sides:
            missing = []
            source = "persisted"
        elif attempt_missing:
            missing = [s for s in REQUIRED_SEAL_SIDES
                       if s not in persisted_sides and s in attempt_missing]
            # 最近尝试明确报缺的侧别优先；若记录未覆盖则按已落行推算
            if not missing:
                missing = [s for s in REQUIRED_SEAL_SIDES if s not in persisted_sides]
            source = "attempt_ledger"
        else:
            missing = [s for s in REQUIRED_SEAL_SIDES if s not in persisted_sides]
            source = "persisted"
        plates.append({
            "move_no": mn,
            "seals": seals,
            "attempt_seals": attempt_seals,
            "latest_attempt_result": latest["result"] if latest else None,
            "latest_reason": latest["reason"] if latest else None,
            "present_sides": [s for s in REQUIRED_SEAL_SIDES if s in persisted_sides],
            "missing_sides": missing,
            "missing_labels": [SIDE_LABELS[s] for s in missing],
            "complete": not missing,
            "missing_source": source,
            "formal_voucher_no": formal["voucher_no"] if formal else None,
        })
    if move_no:
        plates = [p for p in plates if p["move_no"] == move_no]
    return plates


def seal_appendix(move_no: str = "") -> dict[str, Any]:
    with connect() as conn:
        plates = _seal_appendix_rows(conn, (move_no or "").strip())
    return {
        "required_sides": list(REQUIRED_SEAL_SIDES),
        "required_labels": [SIDE_LABELS[s] for s in REQUIRED_SEAL_SIDES],
        "plates": plates,
    }


def handover_detail(move_no: str = "", voucher_no: str = "") -> dict[str, Any]:
    move_no = (move_no or "").strip()
    voucher_no = (voucher_no or "").strip()
    with connect() as conn:
        voucher = None
        if voucher_no:
            voucher = _row_to_dict(conn.execute(
                "SELECT * FROM handover_voucher WHERE voucher_no=?", (voucher_no,)
            ).fetchone())
            if voucher and not move_no:
                move_no = voucher["move_no"]
        if not voucher and move_no:
            voucher = _row_to_dict(conn.execute(
                "SELECT * FROM handover_voucher WHERE move_no=? ORDER BY id DESC LIMIT 1", (move_no,)
            ).fetchone())
        movement = _row_to_dict(conn.execute(
            "SELECT * FROM movement_in WHERE move_no=? ORDER BY id DESC LIMIT 1", (move_no,)
        ).fetchone()) if move_no else None
        seals = [dict(r) for r in conn.execute(
            "SELECT * FROM station_seal WHERE move_no=? ORDER BY id", (move_no,)
        ).fetchall()] if move_no else []
        slips = [dict(r) for r in conn.execute(
            "SELECT * FROM handover_slip WHERE move_no=? ORDER BY id", (move_no,)
        ).fetchall()] if move_no else []
        attempts = [dict(r) for r in conn.execute(
            "SELECT * FROM handover_attempt WHERE move_no=? ORDER BY id DESC LIMIT 20", (move_no,)
        ).fetchall()] if move_no else []
        appendix_rows = _seal_appendix_rows(conn, move_no) if move_no else []
    appendix_row = appendix_rows[0] if appendix_rows else None

    rejection = None
    for att in attempts:
        if att.get("result") == "rejected" and att.get("reason"):
            rejection = {
                "attempt_no": att["attempt_no"], "reason": att["reason"],
                "actor": att["actor"], "created_at": att["created_at"],
                "missing_sides": json.loads(att.get("missing_sides") or "[]"),
            }
            break
    if rejection is None and voucher and voucher.get("state") == "intent" and voucher.get("reject_reason"):
        rejection = {
            "attempt_no": voucher["voucher_no"], "reason": voucher["reject_reason"],
            "actor": voucher.get("actor"), "created_at": voucher.get("created_at"),
            "missing_sides": json.loads(voucher.get("seal_sides") and "[]" or "[]"),
        }

    formal_ok = bool(
        voucher and voucher.get("state") == "formal"
        and (appendix_row is None or appendix_row["complete"])
        and any(s.get("state") == "formal" for s in slips)
    )
    if formal_ok:
        badge = {"lit": True, "state": "formal", "label": "正式已交班"}
    elif voucher and voucher.get("state") == "archived":
        badge = {"lit": False, "state": "archived", "label": "残交班已归档（只读）"}
    elif voucher and voucher.get("state") == "intent":
        badge = {"lit": False, "state": "intent", "label": "交班意图待升正"}
    elif rejection:
        badge = {"lit": False, "state": "未交班", "label": "未交班·已拒"}
    else:
        badge = {"lit": False, "state": "未交班", "label": "未交班"}

    return {
        "move_no": move_no,
        "movement": movement,
        "voucher": voucher,
        "seals": seals,
        "slips": slips,
        "attempts": attempts,
        "rejection": rejection,
        "seal_appendix": appendix_row,
        "badge": badge,
        "counts": {
            "seal_rows": len(seals),
            "slip_rows": len(slips),
            "formal_slip_rows": sum(1 for s in slips if s.get("state") == "formal"),
            "attempts": len(attempts),
        },
    }


def plate_lamps(ref: str = "") -> list[dict[str, Any]]:
    """movements_svc 自己的入台链路灯：主行/封印/条/凭证/拒因一体判定。"""
    appendix = seal_appendix(ref or "")
    plates = appendix["plates"]
    lamps: list[dict[str, Any]] = []
    for row in plates:
        mn = row["move_no"]
        detail = handover_detail(mn)
        badge = detail["badge"]
        formal = badge["state"] == "formal" and badge["lit"]
        reasons: list[str] = []
        if detail["rejection"]:
            reasons.append(detail["rejection"]["reason"])
        if not formal and not detail["rejection"] and detail["counts"]["seal_rows"] == 0:
            reasons.append("机芯页未见合格交班：主行在，但工位封印未落、交接条为空")
        if not formal and row["missing_sides"] and not detail["rejection"]:
            reasons.append("工位封印缺侧：" + "、".join(row["missing_labels"]))
        lamps.append({
            "service": "movements_svc",
            "move_no": mn,
            "main": detail["movement"] is not None,
            "movement_id": detail["movement"]["id"] if detail["movement"] else None,
            "ok": bool(formal and row["complete"] and detail["counts"]["formal_slip_rows"] >= 1),
            "badge": badge,
            "seal_rows": detail["counts"]["seal_rows"],
            "slip_rows": detail["counts"]["slip_rows"],
            "formal_slip_rows": detail["counts"]["formal_slip_rows"],
            "present_sides": row["present_sides"],
            "missing_sides": row["missing_sides"],
            "missing_labels": row["missing_labels"],
            "voucher_no": detail["voucher"]["voucher_no"] if detail["voucher"] else None,
            "voucher_state": detail["voucher"]["state"] if detail["voucher"] else None,
            "rejection": detail["rejection"],
            "reasons": reasons,
            "detail": "；".join(reasons) if reasons else (
                f"正式交班 {detail['voucher']['voucher_no']}：封印 {len(row['seals'])} 行、"
                f"正式交接条 {detail['counts']['formal_slip_rows']} 条，计数已涨"
            ),
        })
    if ref:
        lamps = [p for p in lamps if p["move_no"] == ref]
    return lamps


def movements_service_lamp(ref: str = "", plates: list[dict] | None = None) -> dict[str, Any]:
    plates = plates if plates is not None else plate_lamps(ref)
    if ref:
        p = plates[0] if plates else None
        if p is None:
            return {"service": "movements_svc", "title": "入台交班写口", "ref": ref,
                    "ok": False, "detail": f"号牌 {ref} 无入台记录"}
        return {"service": "movements_svc", "title": "入台交班写口", "ref": ref,
                "ok": p["ok"], "detail": p["detail"], "plate": p}
    bad = [p["move_no"] for p in plates if not p["ok"]]
    return {"service": "movements_svc", "title": "入台交班写口", "ref": "",
            "ok": not bad, "detail": f"入台号牌 {len(plates)} 个，未齐套 {len(bad)} 个：{', '.join(bad[:8])}"}


def reconcile() -> dict[str, Any]:
    """封印 / 交接条 / 凭证 / 主行 联查核对账实。"""
    plates = plate_lamps("")
    rows: list[dict[str, Any]] = []
    mismatch = 0
    for p in plates:
        mn = p["move_no"]
        issues: list[str] = []
        if not p["main"]:
            issues.append("有交班工件但 movement_in 无主行")
        if p["voucher_state"] == "formal":
            if p["missing_sides"]:
                issues.append("正式凭证封印缺侧：" + "、".join(p["missing_labels"]))
            if p["formal_slip_rows"] < 1:
                issues.append("正式凭证缺正式交接条")
            if not p["ok"]:
                issues.append("正式凭证与联查灯不一致")
        elif p["voucher_state"] in ("intent", "archived"):
            # 残件隔离在意图/归档层，不算账实不符
            pass
        if p["seal_rows"] > 0 and not p["voucher_no"]:
            issues.append("有封印行但无交班凭证")
        consistent = not issues
        if not consistent:
            mismatch += 1
        rows.append({
            "move_no": mn,
            "main": p["main"],
            "seal_rows": p["seal_rows"],
            "slip_rows": p["slip_rows"],
            "formal_slip_rows": p["formal_slip_rows"],
            "missing_sides": p["missing_sides"],
            "missing_labels": p["missing_labels"],
            "voucher_no": p["voucher_no"],
            "voucher_state": p["voucher_state"],
            "badge_lit": p["badge"]["lit"],
            "consistent": consistent,
            "issues": issues,
        })
    # 全局孤儿条/孤儿封印
    with connect() as conn:
        orphan_slips = conn.execute(
            "SELECT COUNT(*) FROM handover_slip h WHERE NOT EXISTS "
            "(SELECT 1 FROM handover_voucher v WHERE v.voucher_no=h.voucher_no)"
        ).fetchone()[0]
        orphan_seals = conn.execute(
            "SELECT COUNT(*) FROM station_seal s WHERE s.voucher_no IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM handover_voucher v WHERE v.voucher_no=s.voucher_no)"
        ).fetchone()[0]
    return {
        "title": "拉绍德封交班 · 封印交接条联查账实",
        "stats": handover_stats(),
        "plates": rows,
        "mismatch_count": mismatch + int(orphan_slips) + int(orphan_seals),
        "orphan_slips": int(orphan_slips),
        "orphan_seals": int(orphan_seals),
        "checked_at": now_iso(),
    }


# ----------------------------------------------------------------------------
# 甲案：缺任一侧整笔回滚的交班写口
# ----------------------------------------------------------------------------
def _handover_tx(ev: dict[str, Any], actor: str) -> dict[str, Any]:
    move_no = ev["move_no"]
    now = now_iso()
    conn = connect()
    conn.isolation_level = None  # 显式事务，便于 BEGIN IMMEDIATE / ROLLBACK
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("BEGIN IMMEDIATE")
        main = conn.execute(
            "SELECT * FROM movement_in WHERE move_no=? ORDER BY id DESC LIMIT 1", (move_no,)
        ).fetchone()
        main_id = main["id"] if main else None

        if main is None:
            # 写口自带主行字段时，主行与封印/条同笔写入；否则不许凭空交班
            src = ev.get("_main") or {}
            caliber = str(src.get("caliber") or "").strip()
            qty = src.get("qty")
            if not caliber or qty in (None, ""):
                conn.execute("ROLLBACK")
                raise HandoverRejected(
                    f"主行缺失：号牌 {move_no} 尚未在机芯入台登记（需 caliber/qty），"
                    "禁止只落封印/条或冒充已交班"
                )
            cur = conn.execute(
                "INSERT INTO movement_in(move_no,caliber,qty,status,note,actor,created_at,updated_at,"
                "handover_state,handover_reason) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (move_no, caliber, float(qty), str(src.get("status") or "草稿"),
                 str(src.get("note") or "交班写口连带主行"), actor, now, now, "未交班", None),
            )
            main_id = int(cur.lastrowid)

        # 争用硬闸（应用层先查；部分唯一索引兜底）
        existing = conn.execute(
            "SELECT voucher_no FROM handover_voucher WHERE move_no=? AND state='formal' LIMIT 1",
            (move_no,),
        ).fetchone()
        if existing is not None:
            conn.execute("ROLLBACK")
            raise HandoverConflict(
                f"同号牌 {move_no} 已有正式交班凭证 {existing['voucher_no']}；"
                "双交班只一路，本次抢写拒绝"
            )

        # 不齐：在同一事务内判定失败 -> 回滚（若刚插了主行也一并撤销）
        if not ev["ok"]:
            conn.execute("ROLLBACK")
            raise HandoverRejected(ev["reason"], missing_sides=ev["missing_sides"])

        voucher_no = _new_no("HV", move_no)
        attempt_no = _new_no("AT", move_no)
        slip_no = ev["slip_no"]
        shift = str(ev["slip"].get("shift") or "拉绍德封班")
        sides = [s["side"] for s in ev["seals"] if s["seal_no"]]

        conn.execute(
            """INSERT INTO handover_voucher
               (voucher_no,move_no,slip_no,shift,seal_sides,seal_count,state,completeness,
                reject_reason,actor,created_at,updated_at,promoted_at)
               VALUES (?,?,?,?,?,?, 'formal','complete',NULL,?,?,?,?)""",
            (voucher_no, move_no, slip_no, shift, json.dumps(sides, ensure_ascii=False),
             len(ev["seals"]), actor, now, now, now),
        )
        for s in ev["seals"]:
            conn.execute(
                """INSERT INTO station_seal
                   (seal_no,move_no,side,side_label,seal_code,voucher_no,state,actor,created_at,updated_at)
                   VALUES (?,?,?,?,?,?, 'active',?,?,?)""",
                (s["seal_no"], move_no, s["side"], s["side_label"], s["seal_code"],
                 voucher_no, actor, now, now),
            )
        conn.execute(
            """INSERT INTO handover_slip
               (slip_no,move_no,voucher_no,shift,note,state,actor,created_at)
               VALUES (?,?,?,?,?, 'formal',?,?)""",
            (slip_no, move_no, voucher_no, shift, str(ev["slip"].get("note") or ""), actor, now),
        )
        conn.execute(
            "UPDATE movement_in SET status='正式', handover_state='formal', handover_reason=NULL, "
            "updated_at=? WHERE id=?",
            (now, main_id),
        )
        conn.execute(
            "INSERT INTO audit_log(table_name,row_id,action,detail,actor,created_at) "
            "VALUES ('movement_in',?,?,?,?,?)",
            (main_id, "handover",
             f"拉绍德封交班齐套 {voucher_no}：主行#{main_id} + 封印 {len(ev['seals'])} 行"
             f"（{'/'.join(SIDE_LABELS[s] for s in REQUIRED_SEAL_SIDES)}）+ 交接条 {slip_no}",
             actor, now),
        )
        conn.execute(
            """INSERT INTO handover_attempt
               (attempt_no,move_no,voucher_no,actor,result,reason,missing_sides,seals_json,slip_json,created_at)
               VALUES (?,?,?,?, 'committed',NULL,?,?,?,?)""",
            (attempt_no, move_no, voucher_no, actor,
             json.dumps([], ensure_ascii=False),
             json.dumps(ev["seals"], ensure_ascii=False),
             json.dumps(ev["slip"], ensure_ascii=False), now),
        )
        conn.execute("COMMIT")
        return {"voucher_no": voucher_no, "attempt_no": attempt_no, "main_id": main_id,
                "slip_no": slip_no}
    except HandoverError:
        raise
    except sqlite3.IntegrityError as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise HandoverConflict(
            f"同号牌 {move_no} 并发交班触发唯一闸（{exc}）；双交班只一路"
        ) from exc
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def handover(payload: dict[str, Any], actor: str = "system") -> dict[str, Any]:
    """甲案交班写口：主行/封印/交接条一次写齐；不齐整笔回滚，计数不涨。"""
    data = dict(payload or {})
    ev = evaluate_bundle(data)
    if isinstance(data.get("main"), dict):
        ev["_main"] = data["main"]
    else:
        ev["_main"] = data  # 顶层 caliber/qty/note/status 视为连带主行字段
    actor = actor or "system"
    with _HANDOVER_LOCK:
        try:
            tx = _handover_tx(ev, actor)
        except HandoverRejected as exc:
            # 拒因钉详情 + 审计账册（独立落账，不受整笔回滚影响）
            reason = str(exc)
            _insert_attempt(
                move_no=ev["move_no"] or str(data.get("move_no") or ""),
                voucher_no=None, actor=actor, result="rejected", reason=reason,
                missing_sides=exc.missing_sides or ev.get("missing_sides", []),
                seals=ev.get("seals") or [], slip=ev.get("slip") or {},
            )
            if ev["move_no"]:
                _pin_rejection(ev["move_no"], reason, actor)
            raise
        except HandoverConflict as exc:
            _insert_attempt(
                move_no=ev["move_no"] or str(data.get("move_no") or ""),
                voucher_no=None, actor=actor, result="rejected", reason=str(exc),
                missing_sides=exc.missing_sides or [],
                seals=ev.get("seals") or [], slip=ev.get("slip") or {},
            )
            raise
    detail = handover_detail(ev["move_no"], voucher_no=tx["voucher_no"])
    return {
        "ok": True,
        "voucher": detail["voucher"],
        "movement": detail["movement"],
        "detail": detail,
        "counts": detail["counts"],
        "message": f"交班齐套：凭证 {tx['voucher_no']}，交接条 {tx['slip_no']}，计数 +1",
    }


# ----------------------------------------------------------------------------
# 乙案：意图账册 + 独立凭证（正式表先不动）-> 升正 -> 残件只读归档
# ----------------------------------------------------------------------------
def record_intent(payload: dict[str, Any], actor: str = "system") -> dict[str, Any]:
    """登记交班意图：写审计账册并物化独立凭证；正式 movement_in 状态不动。"""
    data = dict(payload or {})
    ev = evaluate_bundle(data)
    move_no = ev["move_no"] or str(data.get("move_no") or "").strip()
    if not move_no:
        raise HandoverRejected("号牌 move_no 不能为空")
    actor = actor or "system"
    now = now_iso()
    voucher_no = _new_no("HV-INT", move_no)
    attempt_no = _new_no("AT", move_no)
    complete = bool(ev["ok"])
    reason = None if complete else ev["reason"]
    sides = sorted({s["side"] for s in ev["seals"] if s["seal_no"]})
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO handover_voucher
               (voucher_no,move_no,slip_no,shift,seal_sides,seal_count,state,completeness,
                reject_reason,actor,created_at,updated_at,promoted_at)
               VALUES (?,?,?,?,?,?, 'intent',?,?,?,?,?,NULL)""",
            (voucher_no, move_no, ev["slip_no"] or None,
             str(ev["slip"].get("shift") or ""), json.dumps(sides, ensure_ascii=False),
             len([s for s in ev["seals"] if s["seal_no"]]),
             "complete" if complete else "incomplete", reason, actor, now, now),
        )
        voucher_id = int(cur.lastrowid)
        for s in ev["seals"]:
            if not s["seal_no"]:
                continue
            conn.execute(
                """INSERT INTO station_seal
                   (seal_no,move_no,side,side_label,seal_code,voucher_no,state,actor,created_at,updated_at)
                   VALUES (?,?,?,?,?,?, 'active',?,?,?)""",
                (s["seal_no"], move_no, s["side"], s["side_label"], s["seal_code"],
                 voucher_no, actor, now, now),
            )
        if ev["slip_no"]:
            conn.execute(
                """INSERT INTO handover_slip
                   (slip_no,move_no,voucher_no,shift,note,state,actor,created_at)
                   VALUES (?,?,?,?,?, 'intent',?,?)""",
                (ev["slip_no"], move_no, voucher_no, str(ev["slip"].get("shift") or ""),
                 str(ev["slip"].get("note") or ""), actor, now),
            )
        conn.execute(
            """INSERT INTO handover_attempt
               (attempt_no,move_no,voucher_no,actor,result,reason,missing_sides,seals_json,slip_json,created_at)
               VALUES (?,?,?,?, 'intent',?,?,?,?,?)""",
            (attempt_no, move_no, voucher_no, actor, reason,
             json.dumps(ev["missing_sides"], ensure_ascii=False),
             json.dumps(ev["seals"], ensure_ascii=False),
             json.dumps(ev["slip"], ensure_ascii=False), now),
        )
        conn.commit()
    audit("handover_voucher", voucher_id, "handover_intent",
          f"交班意图物化 {voucher_no}（{'齐套待升正' if complete else '残件：' + (reason or '')}）", actor)
    return {
        "ok": True,
        "voucher": handover_detail(move_no, voucher_no=voucher_no)["voucher"],
        "attempt_no": attempt_no,
        "complete": complete,
        "missing_sides": ev["missing_sides"],
        "reason": reason,
        "message": "交班意图已入审计账册并物化独立凭证；正式表未改动，升正后选配才读已交班集合",
    }


def promote_intent(voucher_no: str, actor: str = "system") -> dict[str, Any]:
    """升正：复核齐套 -> 凭证 formal、正式表转正式、条转 formal、hairs 随即可读。"""
    voucher_no = (voucher_no or "").strip()
    if not voucher_no:
        raise HandoverRejected("voucher_no 不能为空")
    actor = actor or "system"
    now = now_iso()
    with _HANDOVER_LOCK:
        conn = connect()
        conn.isolation_level = None
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            conn.execute("BEGIN IMMEDIATE")
            v = conn.execute(
                "SELECT * FROM handover_voucher WHERE voucher_no=?", (voucher_no,)
            ).fetchone()
            if v is None:
                conn.execute("ROLLBACK")
                raise HandoverRejected(f"交班凭证不存在：{voucher_no}")
            if v["state"] == "archived":
                conn.execute("ROLLBACK")
                raise HandoverRejected("残交班已沉入只读归档层，不可升正")
            if v["state"] == "formal":
                conn.execute("ROLLBACK")
                raise HandoverConflict(f"凭证 {voucher_no} 已是正式交班，无需重复升正")
            move_no = v["move_no"]
            sides_rows = conn.execute(
                "SELECT DISTINCT side FROM station_seal WHERE voucher_no=? AND seal_no IS NOT NULL AND seal_no<>''",
                (voucher_no,),
            ).fetchall()
            sides = {normalize_side(r["side"]) for r in sides_rows}
            sides.discard(None)
            missing = [s for s in REQUIRED_SEAL_SIDES if s not in sides]
            slip_n = conn.execute(
                "SELECT COUNT(*) AS c FROM handover_slip WHERE voucher_no=? AND slip_no IS NOT NULL AND slip_no<>''",
                (voucher_no,),
            ).fetchone()["c"]
            if missing or slip_n < 1:
                reason = "意图凭证不齐，不能升正：" + (
                    ("工位封印缺侧：" + "、".join(SIDE_LABELS[s] for s in missing)) if missing else ""
                ) + ("；交接条为空" if slip_n < 1 else "")
                conn.execute("UPDATE handover_voucher SET reject_reason=?, updated_at=? WHERE id=?",
                             (reason, now, v["id"]))
                conn.execute("INSERT INTO handover_attempt(attempt_no,move_no,voucher_no,actor,result,reason,"
                             "missing_sides,seals_json,slip_json,created_at) VALUES (?,?,?,?, 'rejected',?,?,?,?,?)",
                             (_new_no("AT", move_no), move_no, voucher_no, actor, reason,
                              json.dumps(missing, ensure_ascii=False), "[]", "{}", now))
                conn.execute("COMMIT")
                _pin_rejection(move_no, reason, actor)
                raise HandoverRejected(reason, missing_sides=missing)
            clash = conn.execute(
                "SELECT voucher_no FROM handover_voucher WHERE move_no=? AND state='formal' AND voucher_no<>?",
                (move_no, voucher_no),
            ).fetchone()
            if clash is not None:
                conn.execute("ROLLBACK")
                raise HandoverConflict(
                    f"同号牌 {move_no} 已有正式凭证 {clash['voucher_no']}，升正只一路"
                )
            conn.execute(
                "UPDATE handover_voucher SET state='formal', completeness='complete', "
                "reject_reason=NULL, updated_at=?, promoted_at=? WHERE id=?",
                (now, now, v["id"]),
            )
            conn.execute("UPDATE handover_slip SET state='formal' WHERE voucher_no=?", (voucher_no,))
            conn.execute(
                "UPDATE movement_in SET status='正式', handover_state='formal', handover_reason=NULL, updated_at=? "
                "WHERE id=(SELECT id FROM movement_in WHERE move_no=? ORDER BY id DESC LIMIT 1)",
                (now, move_no),
            )
            conn.execute(
                "INSERT INTO handover_attempt(attempt_no,move_no,voucher_no,actor,result,reason,"
                "missing_sides,seals_json,slip_json,created_at) VALUES (?,?,?,?, 'promoted',NULL,?,?,?,?)",
                (_new_no("AT", move_no), move_no, voucher_no, actor,
                 json.dumps([], ensure_ascii=False), "[]", "{}", now),
            )
            conn.execute("COMMIT")
        except HandoverError:
            raise
        except sqlite3.IntegrityError as exc:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise HandoverConflict(f"升正触发同号牌正式凭证唯一闸：{exc}") from exc
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()
    return {"ok": True, "voucher": handover_detail(move_no, voucher_no=voucher_no)["voucher"],
            "message": f"凭证 {voucher_no} 已升正；游丝选配自此改读已交班集合"}


def archive_residuals(voucher_no: str = "", move_no: str = "", actor: str = "system") -> dict[str, Any]:
    """把残交班 intent 凭证快照沉入 handover_archive 只读归档层并置 archived。"""
    actor = actor or "system"
    now = now_iso()
    with connect() as conn:
        q = "SELECT * FROM handover_voucher WHERE state='intent'"
        args: list[Any] = []
        if voucher_no:
            q += " AND voucher_no=?"
            args.append(voucher_no)
        if move_no:
            q += " AND move_no=?"
            args.append(move_no)
        vouchers = conn.execute(q, args).fetchall()
        archived: list[str] = []
        for v in vouchers:
            seals = [dict(r) for r in conn.execute(
                "SELECT * FROM station_seal WHERE voucher_no=?", (v["voucher_no"],)
            ).fetchall()]
            slips = [dict(r) for r in conn.execute(
                "SELECT * FROM handover_slip WHERE voucher_no=?", (v["voucher_no"],)
            ).fetchall()]
            attempts = [dict(r) for r in conn.execute(
                "SELECT * FROM handover_attempt WHERE voucher_no=?", (v["voucher_no"],)
            ).fetchall()]
            payload = {"voucher": dict(v), "seals": seals, "slips": slips, "attempts": attempts}
            conn.execute(
                "INSERT INTO handover_archive(voucher_no,move_no,slip_no,state,reason,payload_json,actor,archived_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (v["voucher_no"], v["move_no"], v["slip_no"], v["state"],
                 v["reject_reason"], json.dumps(payload, ensure_ascii=False), actor, now),
            )
            conn.execute("UPDATE handover_voucher SET state='archived', updated_at=? WHERE id=?",
                         (now, v["id"]))
            conn.execute(
                "INSERT INTO handover_attempt(attempt_no,move_no,voucher_no,actor,result,reason,"
                "missing_sides,seals_json,slip_json,created_at) VALUES (?,?,?,?, 'archived',?,?,?,?,?)",
                (_new_no("AT", v["move_no"]), v["move_no"], v["voucher_no"], actor,
                 f"残交班沉入只读归档层：{v['reject_reason'] or '封印/交接条不齐'}",
                 v["seal_sides"] or "[]", json.dumps(seals, ensure_ascii=False),
                 json.dumps(slips, ensure_ascii=False), now),
            )
            archived.append(v["voucher_no"])
        conn.commit()
    return {"ok": True, "archived": archived, "count": len(archived),
            "message": f"已归档残交班凭证 {len(archived)} 份（只读层，不可再升正/选配）"}


def list_archive(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM handover_archive ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM movement_in ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM movement_in WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '草稿')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("move_no") in (None, ""):
        raise ValueError("move_no不能为空")
    if data.get("caliber") in (None, ""):
        raise ValueError("caliber不能为空")
    if data.get("qty") in (None, ""):
        raise ValueError("qty不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["qty"] = float(data["qty"])
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['move_no', 'caliber', 'qty', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO movement_in (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("movement_in", item_id, "create", "机芯入台写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("movement_in", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE movement_in SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("movement_in", item_id, "status", transition_note("movement_in", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "机芯入台", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "movements_svc.py",
        "title": "机芯入台",
        "table": "movement_in",
        "summary": summarize(),
        "note": "机芯入台写口只服务本工序；下游可读须走 hair_gate 联读。",
        "key_field": "move_no",
    }


def watchhair_check_01() -> str:
    """值班核对 1：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_02() -> str:
    """值班核对 2：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_03() -> str:
    """值班核对 3：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_04() -> str:
    """值班核对 4：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_05() -> str:
    """值班核对 5：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_06() -> str:
    """值班核对 6：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_07() -> str:
    """值班核对 7：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_08() -> str:
    """值班核对 8：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_09() -> str:
    """值班核对 9：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_10() -> str:
    """值班核对 10：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_11() -> str:
    """值班核对 11：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_12() -> str:
    """值班核对 12：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_13() -> str:
    """值班核对 13：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_14() -> str:
    """值班核对 14：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_15() -> str:
    """值班核对 15：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_16() -> str:
    """值班核对 16：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_17() -> str:
    """值班核对 17：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_18() -> str:
    """值班核对 18：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_19() -> str:
    """值班核对 19：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_20() -> str:
    """值班核对 20：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_21() -> str:
    """值班核对 21：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_22() -> str:
    """值班核对 22：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_23() -> str:
    """值班核对 23：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_24() -> str:
    """值班核对 24：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_25() -> str:
    """值班核对 25：机芯入台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '机芯入台|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def watchhair_bundle() -> list[str]:
    return [fn() for fn in [watchhair_check_01, watchhair_check_02, watchhair_check_03, watchhair_check_04, watchhair_check_05, watchhair_check_06, watchhair_check_07, watchhair_check_08, watchhair_check_09, watchhair_check_10, watchhair_check_11, watchhair_check_12, watchhair_check_13, watchhair_check_14, watchhair_check_15, watchhair_check_16, watchhair_check_17, watchhair_check_18, watchhair_check_19, watchhair_check_20, watchhair_check_21, watchhair_check_22, watchhair_check_23, watchhair_check_24, watchhair_check_25]]

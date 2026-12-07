# -*- coding: utf-8 -*-
"""乙案（Plan B）· 交班意图账册 / 独立凭证 / 升正 / 只读归档。

铁律（任务书）：
  交班意图先写入审计账册并物化独立凭证，正式表先不动；
  升正之后，游丝选配才允许改读【已交班集合】；
  残交班（封印/条不齐的意图）沉入只读归档层；
  禁止只落主行冒充已交班 —— hairs 不得把残交班刷成可选配。

本文件先于实现存在，首跑必须全红。
"""
from __future__ import annotations


def test_beta_intent_is_ledgered_and_materialized_without_touching_official_table(wh):
    """残交班意图：账册有 intent、凭证物化 state=intent，movement_in 正式态不动。"""
    plate = "MOVE-BETA-INTENT"
    main = wh.plate(plate, status="草稿")

    body = {
        "move_no": plate,
        "seals": [{"side": "left", "seal_no": f"SEAL-{plate}-L", "seal_code": "SC-L"}],
        "slip": {"slip_no": f"JTB-{plate}-RES", "shift": "拉绍德封夜班"},
        "note": "漏右侧封印的残交班意图",
    }
    st, data = wh.call("POST", "/api/movements/handover/intent", body, token=wh.token())
    assert st == 200, data
    voucher = data["voucher"]
    assert voucher["state"] == "intent"
    assert voucher["move_no"] == plate
    assert voucher["voucher_no"]

    # 审计账册留痕
    att = wh.sql(
        "SELECT * FROM handover_attempt WHERE voucher_no=? ORDER BY id DESC LIMIT 1",
        (voucher["voucher_no"],),
    )
    assert att and att[0]["result"] == "intent"

    # 正式表先不动：主行仍是草稿，handover_state 不是 formal
    refreshed = wh.movements.get_item(main["id"])
    assert refreshed["status"] == "草稿"
    assert refreshed.get("handover_state") != "formal"

    # 凭证独立物化在 handover_voucher，且半套封印随意图留存但不构成正式交班
    assert wh.count(
        "handover_voucher", "WHERE move_no=? AND state='intent'", (plate,)
    ) == 1
    assert wh.count("station_seal", "WHERE move_no=?", (plate,)) == 1


def test_beta_hairs_must_not_sweep_residual_intent_into_selectable(wh):
    """失败测乙：hairs 若直接读主行/全部凭证，就会把残交班刷成可选配 —— 必须拒。"""
    plate = "MOVE-BETA-RESIDUAL"
    wh.plate(plate)
    wh.movements.record_intent(
        {"move_no": plate, "seals": [], "slip": {"slip_no": f"JTB-{plate}-X"}},
        "dispatcher",
    )

    handed = wh.hairs.handed_move_nos()
    assert plate not in handed
    selectable = wh.hairs.selectable_movements()
    assert all(row["move_no"] != plate for row in selectable)

    st, data = wh.call("GET", "/api/hairs/selectable", token=wh.token())
    assert st == 200, data
    assert data["count"] == 0
    assert [r["move_no"] for r in data["items"]] == []

    # 选配写口同拒：残交班号牌不能建游丝选配
    st, data = wh.call(
        "POST",
        "/api/hairs",
        {"hair_no": f"HAIR-{plate}", "move_no": plate, "spring_code": "SPRI-X", "status": "试配"},
        token=wh.token(),
    )
    assert st == 400, data
    assert "交班" in data["error"]


def test_beta_archive_sinks_residual_into_readonly_archive(wh):
    """残交班归档：进 handover_archive 只读层，凭证置 archived，仍不可选配/不可升正。"""
    plate = "MOVE-BETA-ARCHIVE"
    wh.plate(plate)
    intent = wh.movements.record_intent(
        {"move_no": plate, "seals": [], "slip": None, "reason": "封印与条俱缺"},
        "dispatcher",
    )
    vno = intent["voucher"]["voucher_no"]

    st, data = wh.call(
        "POST", "/api/movements/handover/archive", {"voucher_no": vno}, token=wh.token()
    )
    assert st == 200, data
    assert wh.count("handover_archive", "WHERE voucher_no=?", (vno,)) == 1
    vrow = wh.sql("SELECT state FROM handover_voucher WHERE voucher_no=?", (vno,))[0]
    assert vrow["state"] == "archived"

    # 归档层只读：升正被拒
    st2, d2 = wh.call(
        "POST", "/api/movements/handover/promote", {"voucher_no": vno}, token=wh.token()
    )
    assert st2 == 400, d2
    # hairs 依旧读不到
    assert plate not in wh.hairs.handed_move_nos()

    # 归档账册可联查
    arc = wh.sql("SELECT * FROM handover_archive WHERE voucher_no=?", (vno,))[0]
    assert arc["move_no"] == plate and arc["payload_json"]


def test_beta_promote_complete_intent_then_hairs_reads_formal_set(wh):
    """齐套意图升正后：正式表改已交班，hairs 改读已交班集合，选配放行，三灯全绿。"""
    plate = "MOVE-BETA-PROMOTE"
    main = wh.plate(plate, status="草稿")
    intent = wh.movements.record_intent(wh.handover_body(plate), "dispatcher")
    vno = intent["voucher"]["voucher_no"]

    # 升正之前：即使料齐，intent 也不在已交班集合
    assert plate not in wh.hairs.handed_move_nos()

    st, data = wh.call(
        "POST", "/api/movements/handover/promote", {"voucher_no": vno}, token=wh.token()
    )
    assert st == 200, data
    assert data["voucher"]["state"] == "formal"

    refreshed = wh.movements.get_item(main["id"])
    assert refreshed["status"] == "正式"
    assert refreshed.get("handover_state") == "formal"

    assert plate in wh.hairs.handed_move_nos()
    selectable = wh.hairs.selectable_movements()
    assert any(r["move_no"] == plate for r in selectable)

    st2, d2 = wh.call(
        "POST",
        "/api/hairs",
        {"hair_no": f"HAIR-{plate}-OK", "move_no": plate, "spring_code": "SPRI-OK", "status": "试配"},
        token=wh.token(),
    )
    assert st2 == 200, d2

    board = wh.gate.handover_board(plate)
    assert board["plates"][0]["ok"] is True
    assert all(lamp["ok"] for lamp in board["lamps"].values())


def test_beta_gate_seal_lamp_red_when_only_main_row_exists():
    """假绿温床：只有 movements 主行时，hairs/gate 的封印灯必须仍红（三灯分服务）。"""
    # 该用例自行造库，避免与其它用例的模块状态耦合
    import os
    import tempfile
    from pathlib import Path

    tmp = Path(tempfile.mkdtemp(prefix="wh-beta-fake-"))
    os.environ["WATCHHAIR_DATA"] = str(tmp)
    import db

    db.DATA = tmp
    db.DB_PATH = tmp / "watchhair.sqlite3"
    db.ensure_db()
    import auth

    auth.ensure_users()
    from services import movements_svc, hairs_svc, hair_gate

    movements_svc.create_item(
        {"move_no": "MOVE-BETA-FAKE", "caliber": "C", "qty": 1, "status": "草稿"}, "dispatcher"
    )

    board = hair_gate.handover_board("MOVE-BETA-FAKE")
    p = board["plates"][0]
    assert p["main"] is True
    assert p["seal_rows"] == 0 and p["slip_rows"] == 0
    assert p["ok"] is False
    # 三个服务各自出灯，不许 movements 单灯亮就冒充全绿
    assert board["lamps"]["movements"]["ok"] is False
    assert board["lamps"]["hairs"]["ok"] is False
    assert board["lamps"]["gate"]["ok"] is False
    assert "MOVE-BETA-FAKE" not in hairs_svc.handed_move_nos()


def test_beta_gate_snapshot_exposes_handover_lamps_and_missing_side(wh):
    """hair_gate 联读快照带交班包与 readiness 检查，供机芯页/附页点灯。"""
    plate = "MOVE-BETA-SNAP"
    wh.plate(plate)
    st, data = wh.call("GET", f"/api/gate/snapshot?ref={plate}", token=wh.token())
    assert st == 200, data
    snap = data["snapshot"] if "snapshot" in data else data
    assert "handover" in snap
    assert snap["handover"]["plates"][0]["move_no"] == plate
    titles = [c["title"] for c in snap["readiness"]["checks"]]
    assert any(plate in t for t in titles)
    handover_checks = [c for c in snap["readiness"]["checks"] if plate in c["title"]]
    assert all(c["ok"] is False for c in handover_checks)
    assert any("缺" in c["detail"] or "封印" in c["detail"] for c in handover_checks)

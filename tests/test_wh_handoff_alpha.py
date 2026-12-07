# -*- coding: utf-8 -*-
"""甲案（Plan A）· 拉绍德封交班整笔原子性。

业务铁律（任务书）：
  交班写口必须把【主行 / 工位封印 / 交接条】一次写齐；
  缺封印或缺交接条 -> 整笔回滚，交班条数一律不涨；
  拒因钉在机芯入台详情；封印附页点出缺侧；正式徽不亮。

本文件先于实现存在，首跑必须全红（handover 写口/表/路由尚不存在）。
"""
from __future__ import annotations

import pytest


def test_alpha_missing_seals_rejects_and_everything_rolls_back(wh):
    """失败测甲：主行在，封印为空 -> 400、计数不涨、封印/条零行、拒因入详情。"""
    plate = "MOVE-ALPHA-NOSEAL"
    wh.plate(plate)

    slips_before = wh.count("handover_slip")
    vouchers_before = wh.count("handover_voucher")
    attempts_before = wh.count("handover_attempt")

    body = wh.handover_body(plate, seals=[])  # 夹具：交班漏封印
    st, data = wh.call("POST", "/api/movements/handover", body, token=wh.token())

    assert st == 400, data
    assert "封印" in data["error"]

    # 过关点 1：交班条数不增（交接条表零新增）
    assert wh.count("handover_slip") == slips_before
    assert wh.count("handover_voucher") == vouchers_before
    # 过关点 3：封印或条零行（整笔回滚，连已带的半套封印也不落）
    assert wh.count("station_seal", "WHERE move_no=?", (plate,)) == 0
    assert wh.count("handover_slip", "WHERE move_no=?", (plate,)) == 0
    # 被拒尝试仍入审计账册（账册不是正式交班表）
    assert wh.count("handover_attempt") == attempts_before + 1
    att = wh.sql(
        "SELECT * FROM handover_attempt WHERE move_no=? ORDER BY id DESC LIMIT 1", (plate,)
    )[0]
    assert att["result"] == "rejected"
    assert "封印" in att["reason"]

    # 过关点 2：拒因钉在入台详情（服务层 + HTTP 详情口同一份）
    detail = wh.movements.handover_detail(plate)
    assert detail["movement"]["move_no"] == plate
    assert detail["rejection"] is not None
    assert "封印" in detail["rejection"]["reason"]
    st2, d2 = wh.call(
        "GET", f"/api/movements/handover?move_no={plate}", token=wh.token()
    )
    assert st2 == 200, d2
    assert "封印" in d2["detail"]["rejection"]["reason"]

    # 机芯页视角：未交班，正式徽不亮
    assert detail["badge"]["lit"] is False
    assert detail["badge"]["state"] in ("未交班", "rejected", "intent", "archived", None)
    assert detail["movement"].get("handover_state") != "formal"

    # hair_gate 联读：该号牌交班灯红，且点出两侧皆缺
    board = wh.gate.handover_board(plate)
    plate_lamp = next(p for p in board["plates"] if p["move_no"] == plate)
    assert plate_lamp["ok"] is False
    missing = set(plate_lamp["missing_sides"])
    assert {"left", "right"} <= missing
    assert any("左" in t or "右" in t for t in plate_lamp["missing_labels"])
    assert board["lamps"]["gate"]["ok"] is False
    assert board["lamps"]["movements"]["ok"] is False
    assert board["lamps"]["hairs"]["ok"] is False


def test_alpha_partial_seal_names_the_missing_side_and_rolls_back(wh):
    """封印只落左侧 -> 附页点出缺[右侧]；甲案整笔回滚，左侧封印也不留行。"""
    plate = "MOVE-ALPHA-MISSSIDE"
    wh.plate(plate)
    body = wh.handover_body(
        plate,
        seals=[{"side": "left", "seal_no": f"SEAL-{plate}-L", "seal_code": "SC-L"}],
    )

    st, data = wh.call("POST", "/api/movements/handover", body, token=wh.token())
    assert st == 400, data
    assert "右侧" in data["error"] or "right" in data["error"].lower()

    appendix = wh.movements.seal_appendix(plate)
    row = next(p for p in appendix["plates"] if p["move_no"] == plate)
    assert row["missing_sides"] == ["right"]
    assert row["missing_labels"] == ["右侧"]
    assert row["complete"] is False

    # 整笔回滚：半套封印行同样零留存
    assert wh.count("station_seal", "WHERE move_no=?", (plate,)) == 0
    assert wh.count("handover_slip", "WHERE move_no=?", (plate,)) == 0


def test_alpha_missing_slip_rolls_back_seals_too(wh):
    """交接条为空 -> 拒绝；已齐的封印随整笔回滚，条数不涨。"""
    plate = "MOVE-ALPHA-NOSLIP"
    wh.plate(plate)
    body = wh.handover_body(plate, slip={})

    st, data = wh.call("POST", "/api/movements/handover", body, token=wh.token())
    assert st == 400, data
    assert "交接条" in data["error"]

    assert wh.count("handover_slip", "WHERE move_no=?", (plate,)) == 0
    assert wh.count("station_seal", "WHERE move_no=?", (plate,)) == 0
    detail = wh.movements.handover_detail(plate)
    assert detail["rejection"] is not None and "交接条" in detail["rejection"]["reason"]


def test_alpha_incomplete_new_plate_rolls_back_main_row_as_well(wh):
    """写口自带主行字段但封印/条不齐：主行同属一笔，回滚后 movements 也无此号牌。"""
    plate = "MOVE-ALPHA-NEWMAIN"
    body = wh.handover_body(
        plate,
        seals=[],
        slip=None,
        caliber="CAL-NEW-9",
        qty=3,
    )
    st, data = wh.call("POST", "/api/movements/handover", body, token=wh.token())
    assert st == 400, data
    assert wh.count("movement_in", "WHERE move_no=?", (plate,)) == 0


def test_alpha_full_bundle_commits_once_and_lights_official_badge(wh):
    """齐备 -> 主行/双封印/交接条/凭证同笔落齐，计数 +1，正式徽亮。"""
    plate = "MOVE-ALPHA-OK"
    main = wh.plate(plate, status="草稿")
    body = wh.handover_body(plate)

    st, data = wh.call("POST", "/api/movements/handover", body, token=wh.token())
    assert st == 200, data
    assert data.get("ok") is True

    assert wh.count("handover_slip", "WHERE move_no=?", (plate,)) == 1
    assert wh.count("station_seal", "WHERE move_no=?", (plate,)) == 2
    assert wh.count("handover_voucher", "WHERE move_no=? AND state='formal'", (plate,)) == 1

    detail = wh.movements.handover_detail(plate)
    assert detail["badge"]["lit"] is True
    assert detail["voucher"]["state"] == "formal"
    # 正式表随升正/交班落为正式态（不再是草稿）
    refreshed = wh.movements.get_item(main["id"])
    assert refreshed["status"] == "正式"
    assert refreshed.get("handover_state") == "formal"

    # 过关点 4（串行重复）：同号牌再交班只一路，计数仍为 1
    body2 = wh.handover_body(
        plate,
        slip={"slip_no": f"JTB-{plate}-2", "shift": "拉绍德封夜班"},
    )
    st2, d2 = wh.call("POST", "/api/movements/handover", body2, token=wh.token())
    assert st2 in (400, 409), d2
    assert wh.count("handover_slip", "WHERE move_no=?", (plate,)) == 1
    assert wh.count("handover_voucher", "WHERE move_no=?", (plate,)) == 1


def test_alpha_observer_role_cannot_write_handover(wh):
    """只读账号（observer）点交班 -> 403，且不落任何工件。"""
    plate = "MOVE-ALPHA-RO"
    wh.plate(plate)
    st, data = wh.call(
        "POST", "/api/movements/handover", wh.handover_body(plate), token=wh.token("observer")
    )
    assert st == 403, data
    assert wh.count("handover_slip", "WHERE move_no=?", (plate,)) == 0
    assert wh.count("station_seal", "WHERE move_no=?", (plate,)) == 0


def test_alpha_reconcile_matches_books_after_rejection_and_commit(wh):
    """封印交接条联查：拒绝后账实一致（零行），齐套后联查无差异。"""
    bad = "MOVE-ALPHA-REC-BAD"
    good = "MOVE-ALPHA-REC-OK"
    wh.plate(bad)
    wh.plate(good)
    wh.call("POST", "/api/movements/handover", wh.handover_body(bad, seals=[]), token=wh.token())
    st, _ = wh.call("POST", "/api/movements/handover", wh.handover_body(good), token=wh.token())
    assert st == 200

    rep = wh.movements.reconcile()
    by = {r["move_no"]: r for r in rep["plates"]}
    assert by[bad]["consistent"] is True
    assert by[bad]["seal_rows"] == 0 and by[bad]["slip_rows"] == 0
    assert by[good]["consistent"] is True
    assert by[good]["seal_rows"] == 2 and by[good]["slip_rows"] == 1
    assert rep["mismatch_count"] == 0

    st2, data2 = wh.call("GET", "/api/movements/reconcile", token=wh.token())
    assert st2 == 200 and data2["reconcile"]["mismatch_count"] == 0

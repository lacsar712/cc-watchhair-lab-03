# -*- coding: utf-8 -*-
"""争用失败测 · 同号牌双会话双交班（拉绍德封抢写）。

两个独立会话（两次登录各自拿 token）在同一时刻对同一号牌提交完整交班：
  硬保证：正式凭证/交接条/封印只落一路；败者拿到明确冲突/拒绝，
  不得静默产出第二条交班计数。数据库层以 BEGIN IMMEDIATE +
  正式凭证部分唯一索引兜底，应用层先查后写。

本文件先于实现存在，首跑必须全红。
配套实跑脚本：scripts/wh_handoff_race.py（对活服务器双会话抢写）。
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor


def _run_double_handover(wh, plate: str, via_http: bool):
    wh.plate(plate)
    barrier = threading.Barrier(2)
    results: list[dict] = []
    lock = threading.Lock()

    def worker(idx: int):
        # 双会话：每个线程独立登录，得到独立 token（等价两个浏览器会话）
        token = wh.login("dispatcher", "watchhair")
        body = wh.handover_body(
            plate,
            seals=[
                {"side": "left", "seal_no": f"SEAL-R{idx}-{plate}-L", "seal_code": f"C{idx}L"},
                {"side": "right", "seal_no": f"SEAL-R{idx}-{plate}-R", "seal_code": f"C{idx}R"},
            ],
            slip={"slip_no": f"JTB-RACE-{idx}-{plate}", "shift": f"抢写班-{idx}"},
        )
        barrier.wait(timeout=15)
        try:
            if via_http:
                st, data = wh.call("POST", "/api/movements/handover", body, token=token)
                with lock:
                    results.append({"lane": idx, "kind": "http", "status": st, "data": data})
            else:
                bundle = wh.movements.handover(body, f"dispatcher-session-{idx}")
                with lock:
                    results.append({"lane": idx, "kind": "svc", "status": "ok", "bundle": bundle})
        except Exception as exc:  # 败者必须是显式冲突/拒绝，而不是脏写
            with lock:
                results.append({
                    "lane": idx,
                    "kind": "svc-err" if not via_http else "http-err",
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                })

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(worker, [0, 1]))
    return results


def _assert_single_path(wh, plate: str, results, via_http: bool):
    if via_http:
        ok = [r for r in results if r.get("status") == 200]
        rejected = [r for r in results if r.get("status") in (400, 409)]
        assert len(ok) == 1, f"应恰好一路 200，实际：{results}"
        assert len(rejected) == 1, f"应恰好一路被拒(400/409)，实际：{results}"
        err = rejected[0]["data"].get("error", "")
        assert "交班" in err or "重复" in err or "一路" in err or "冲突" in err
    else:
        ok = [r for r in results if r.get("status") == "ok"]
        failed = [r for r in results if r.get("status") == "error"]
        assert len(ok) == 1, f"应恰好一路成功，实际：{results}"
        assert len(failed) == 1, f"应恰好一路显式失败，实际：{results}"
        assert failed[0]["error_type"] in ("HandoverConflict", "HandoverRejected", "ValueError")

    # 账实：同号牌正式交班只一路
    assert wh.count("handover_slip", "WHERE move_no=?", (plate,)) == 1
    assert wh.count(
        "handover_voucher", "WHERE move_no=? AND state='formal'", (plate,)
    ) == 1
    assert wh.count("station_seal", "WHERE move_no=?", (plate,)) == 2
    assert wh.count(
        "handover_attempt", "WHERE move_no=? AND result='committed'", (plate,)
    ) == 1
    # 已交班集合也只有这一个号牌
    assert wh.hairs.handed_move_nos() == [plate]


def test_race_service_layer_double_session_only_one_path(wh):
    plate = "MOVE-RACE-SVC"
    results = _run_double_handover(wh, plate, via_http=False)
    _assert_single_path(wh, plate, results, via_http=False)
    # 胜者凭证与交接条可联查
    detail = wh.movements.handover_detail(plate)
    assert detail["badge"]["lit"] is True
    assert len(detail["slips"]) == 1 and len(detail["seals"]) == 2


def test_race_http_layer_two_sessions_concurrent(wh):
    plate = "MOVE-RACE-HTTP"
    results = _run_double_handover(wh, plate, via_http=True)
    _assert_single_path(wh, plate, results, via_http=True)
    # 经 HTTP 读详情同样只见一路
    st, data = wh.call("GET", f"/api/movements/handover?move_no={plate}", token=wh.token())
    assert st == 200
    assert data["detail"]["badge"]["lit"] is True
    assert len(data["detail"]["slips"]) == 1


def test_race_three_sequential_duplicate_attempts_still_single_path(wh):
    """同号牌第三次、第四次重复交班（含不同会话 token）均不得新增计数。"""
    plate = "MOVE-RACE-SEQ"
    wh.plate(plate)
    first = wh.handover_body(plate)
    st, data = wh.call("POST", "/api/movements/handover", first, token=wh.login())
    assert st == 200, data
    for i in range(3):
        body = wh.handover_body(
            plate,
            seals=[
                {"side": "left", "seal_no": f"SEAL-SEQ-{i}-L", "seal_code": "x"},
                {"side": "right", "seal_no": f"SEAL-SEQ-{i}-R", "seal_code": "x"},
            ],
            slip={"slip_no": f"JTB-SEQ-{i}", "shift": "夜班"},
        )
        st, _ = wh.call("POST", "/api/movements/handover", body, token=wh.login())
        assert st in (400, 409)
    assert wh.count("handover_slip", "WHERE move_no=?", (plate,)) == 1
    assert wh.count("handover_voucher", "WHERE move_no=?", (plate,)) == 1

# 钟表游丝校准台 · cc-watchhair-lab

其他垂类 · 钟表游丝校准台（从零新建，禁同皮换骨）。

- 端口：**14300**
- 栈：tornado
- 导航壳：timeline / 主题 gunmetal
- 主链：机芯入台 → 游丝选配 → 摆轮装校 → 等时性测 → 位差测 → 温度补偿 → 走时走字 → 出厂检定签
- 登录：`dispatcher` / `watchhair`；`observer` / `watchhair`
- 禁同骨：切向/粗磨/克拉/品位证/回测批/风控尺
- 15 切口：`题库/watchhair_15切口规划_20261204.md`

```powershell
cd claude-workspace/scripts
python _smoke_lab_access.py --dir ..\cc-watchhair-lab --keep-up
```

## watchhair-03 · 拉绍德封交班（主行 + 工位封印 + 交接条 一次写齐）

- 写口铁律：缺左侧/右侧任一封印或缺交接条，**整笔回滚、交班计数不涨**，拒因同时钉在机芯入台详情与 `handover_attempt` 审计账册。
- 数据域：`movement_in.handover_state/handover_reason`（主行钉因）、`station_seal`（左右封印）、`handover_slip`（计数以 `state='formal'` 为准）、`handover_attempt`（每次尝试账册）、`handover_voucher`（独立凭证 intent/formal/archived；`ux_handover_voucher_formal_move` 部分唯一索引是同号牌双交班只一路的硬闸）、`handover_archive`（只读归档层）。
- 甲乙两案：甲案 `POST /api/movements/handover` 单事务齐套提交/缺件回滚；乙案 `POST /api/movements/handover/intent` 只入账册+物化 intent 凭证（正式表不动）→ `/promote` 复核升正 → `/archive` 残件快照入只读层。升正后 `GET /api/hairs/selectable` 才返回该号牌，hairs 写口对未交班号牌同拒。
- 三服务分灯（同源事实 `movements_svc.formal_handed_map()`，各自独立计算）：`movements_svc` 写口灯、`hairs_svc` 已交班集合读灯、`hair_gate` 四表联查灯；看板 `GET /api/gate/handover?ref=<号牌>`。
- 页面：`movements.html` 交班控制台（正式徽/拒因/三灯/四动作）、新增 `seals.html` 工位封印交接条附页（缺侧点名 + 联查账实 + 归档层）、`hairs.html` 已交班可选配面板、`balances.html` 交班痕读卡；其余五页导航均含封印附页入口。

### 测试（TDD 红→绿，18 项全绿）

```bash
python3 -m venv /tmp/whvenv && /tmp/whvenv/bin/pip install pytest==8.3.3 tornado==6.4.1
/tmp/whvenv/bin/python -m pytest tests/ -q
# tests/test_wh_handoff_alpha.py  甲案：漏封印/漏条整笔回滚、四点契约、observer 403、联查
# tests/test_wh_handoff_beta.py    乙案：意图不动正式表、hairs 拒残、归档只读、升正放行、三灯
# tests/test_wh_handoff_race.py   同号牌双会话 Barrier 并发双交班只一路
```

### 活服务与运维脚本（仅标准库，系统 python3 可跑）

```bash
cd backend && WATCHHAIR_DATA=/tmp/wh-runtime-data WATCHHAIR_PORT=14302 \
  PYTHONPATH=/workspace/backend LAB_FRONTEND=/workspace/frontend \
  /tmp/whvenv/bin/python main.py        # docker 约定宿主 14302 -> 容器 14300

python3 scripts/wh_handoff_race.py --base http://127.0.0.1:14302        # 漏封印挂红 + 双会话抢写
python3 scripts/wh_beta_flow.py   --base http://127.0.0.1:14302        # 乙案意图/升正/归档全流程
python3 scripts/wh_seal_slip_reconcile.py --base http://127.0.0.1:14302   # 封印交接条联查账实
python3 scripts/wh_seal_slip_reconcile.py --db /tmp/wh-runtime-data/watchhair.sqlite3  # 只读直连
node scripts/wh_frontend_contract_check.js   # 9 页 JS 元素 id 契约 + 导航/资源核对
node scripts/wh_frontend_smoke.js           # 无浏览器 vm+DOM 桩运行时冒烟（含点击路径）
```

红/绿与线上脚本证据保存在 `.handoff-evidence/`（red-run-1.txt、green-run-final.txt、script-*-run-*.txt、five-page-tour-http.txt、frontend-*.txt）。

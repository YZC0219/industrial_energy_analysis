# 跨工厂节能投资组合怎么选？

[English](#english) · [方案优先级](opsd-priorities.md) · [分派与核验](opsd-actions.md) · [多日校正与跨厂汇总](opsd-periods.md)

## 为什么需要跨厂组合优化？

单个工厂的[方案优先级](opsd-priorities.md)只解决“这一个厂选哪一档移峰”。当企业面对多个工厂、有限的整改预算、有限的工程人员、实施周期和复核风险上限时，简单按单厂净收益从高到低贪心挑选，往往不是全局最优组合。

能迹现在提供基于 SciPy HiGHS 精确 0-1 混合整数线性规划（MILP）的**跨工厂节能投资组合优化器**：
- **同组互斥**：同一工厂同一天的多档移峰方案（如 `5%`、`10%`、`10% 留余量`、`20%`、`10% 加停机`）最多入选一项，杜绝重复计算收益。
- **全整数分计算**：预算、一次投入、每 run 成本、净收益统一按整数分（`scaled(..., 100)`）计算，无浮点漂移。
- **五维硬约束**：总投资预算（`budget_yuan`）、可用人员（`staff_limit`）、最长实施周期（`max_lead_days`）、单方案及组合总复核风险（`max_review_hours` / `max_total_risk_hours`）、停机确认门控（`confirm_idle`）与最长回本次数（`max_payback_runs`）。
- **两阶段精确求解**：第一阶段最大化风险折减后的整数分组合净收益；第二阶段在同等最优净收益下，依次优先选择总风险更低、一次投入更少、周期更短的组合，并逐条解释每个未入选方案的原因（同组互斥、预算不足、人员不足、风险/周期超限等）。

## 两个内置演练场景

### 1. 德国三厂冻结预测数据（默认 `2016-11-29`，15 个互斥候选）
- 在默认条件（试算 12 次、预算 15 元、人员 2 人、最长周期 14 天、复核上限 24 小时、示例投入与人力假设）下：
  - 入选 **工厂 1 · 10% 留余量**（预计净收益 10.44 元，风险 3/96h）+ **工厂 3 · 10% 留余量**（预计净收益 27.36 元，风险 8/96h），合计投入 12.00 元、人员 2 人、预计净收益 **37.80 元**。
  - 将预算收紧到 **8 元** 或人员收紧到 **1 人** 时，优化器自动保留净收益更高的 **工厂 3 · 10% 留余量（27.36 元）**，并将工厂 1 标为「资源受限未选（预算不足 / 人员不足）」。
- 工厂 2 同期纯移峰收益低于示例执行成本、停机方案风险超限且未确认，系统如实筛除并列明原因。

### 2. 企业 10 万元多厂整改预算演练（8 个跨厂项目，含互斥与长周期/高风险项）
- 在 100,000 元预算、8 名实施人员、45 天最长周期、单方案 24h / 组合 45h 风险上限下，自动排除 60 天超周期项目与 32h 未确认停机项目，并跳过看似单项收益最高但会挤占预算的方案，全局精确选出 4 个项目组合：**预算占用 97,000 元（97%） · 人员 8/8 · 预计组合净收益 154,500 元**。

## 如何在本地工作台使用

1. 运行 `python -m apps.platform --demo`，打开 `http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift`。
2. 点击「整改台账 → 跨厂投资组合优化」，即可在「德国三厂实测数据」与「10 万元多厂预算演练」之间切换，调节预算、人员、周期与风险上限实时求解。
3. **预算敏感性与有效前沿**：页面自动按 `0%–150%` 预算阶梯（7 个档位）求解全局最优净收益并绘制原生 SVG 有效前沿曲线；点击任意预算档位按钮即可一键重算对比边际拐点。
4. **自定义多厂编辑、CSV 批量导入与审批快照导出**：在自定义模式下可展开「编辑自定义候选项目」直接新增/移除项目，也可通过「下载空白模板 CSV ↓」「下载 10 万示例 CSV ↓」在 Excel 批量整理多厂候选项目后「批量导入项目 CSV」一键求解（最多 100 项，严格校验表头、整数分和重复编号）；点击「导出方案 CSV ↓」下载 Excel 明细表，点击「导出审批快照 JSON ↓」下载附带 64 位 SHA-256 不可篡改指纹（`portfolio_token`）、完整约束、有效前沿与筛除原因的审批归档快照；德国三厂模式下每个入选方案行提供「查看逐时与分派 ↗」直达入口。
5. **立项审批台账与一键下发执行追踪**：具有写入权限的管理员可在页面直接提交当前最优组合立项审批（服务端重算并校验 64 位 SHA-256 `portfolio_token` 防止篡改，拒绝空组合），在 SQLite 审批台账中按乐观锁版本完成 `待审批 → 批准 / 退回 / 撤回` 全流程留痕；对**已批准的德国三厂组合立项**，支持通过单事务原子下发（`approved → dispatched`）一键在各入选电表台账生成历史对比演练任务（1 / 7 / 14 / 28 天），并在同一卡片内实时追踪各厂执行进度、三口径汇总（锁定预计 / 历史演练对比 / 现场核验实测，严格不把演练差额计入实测收益）与站点任务直达链接；自定义 10 万演练立项则明确拒绝下发（`409 custom_portfolio_not_dispatchable`）。只读访客仅可查看审批台账与执行追踪。
6. 本功能严格保持**设备侧只读**，不会向现场设备下发控制指令，也不把预计收益记入[已核验实际收益台账](opsd-periods.md)。

## English

[Plan priorities](opsd-priorities.md#english) · [Task ledger](opsd-actions.md#english) · [Multi-day verification & rollup](opsd-periods.md#english)

### Why optimize across sites?

Single-site plan ranking chooses among mutually exclusive load-shifting options for one meter. Across multiple factories with limited capital budget, engineering staff, lead-time limits and risk tolerances, greedy single-site picking can miss the true global optimum.

EnergyTrace solves a two-pass exact 0-1 MILP (`intelligence/optimization/portfolio_optimizer.py`) using integer-cent arithmetic:
- **Mutual exclusivity**: at most one option per site/exclusivity group is selected so savings are never double-counted.
- **Hard constraints**: total upfront budget (`budget_yuan`), staff capacity (`staff_limit`), max implementation lead time (`max_lead_days`), per-plan and portfolio risk caps (`max_risk_hours` / `max_total_risk_hours`), payback cap (`max_payback_runs`), and explicit shutdown confirmation (`confirm_idle`).
- **Transparent audit trail**: every non-selected candidate is explicitly classified (`replaced_by_group`, `resource_constrained`, `review`, `uneconomic`, `incomplete`, `unavailable`) with binding constraint diagnostics.

### API and Verification

- `GET /api/v2/decisions/opsd/portfolio/optimize/defaults` — default German 3-site policy and CNY 100,000 multi-plant example.
- `GET /api/v2/decisions/opsd/portfolio/template.csv` — download a blank or sample (`?sample=true`) UTF-8 BOM CSV template for batch project entry.
- `POST /api/v2/decisions/opsd/portfolio/import-csv` — strictly validate up to 100 multi-plant projects from UTF-8 CSV and solve the exact MILP optimum and 7-point frontier.
- `POST /api/v2/decisions/opsd/portfolio/optimize` — read-only optimization (`source: "opsd"` or `"custom"`), returning the optimal portfolio, monotonic 7-point budget sensitivity `frontier`, and deterministic SHA-256 `portfolio_token`, protected by OPSD plant reader authorization.
- `GET/POST /api/v2/decisions/opsd/portfolio/proposals` and `POST .../proposals/{id}/events` — persistent local SQLite portfolio approval ledger (`proposed → approved / rejected / withdrawn`) with server-side `portfolio_token` tamper verification, optimistic concurrency revisions, and writer authorization / token subject binding.
- `POST /api/v2/decisions/opsd/portfolio/proposals/{id}/dispatch` and `GET .../proposals/{id}/execution` — atomically dispatch an `approved` OPSD portfolio (`approved → dispatched`, single `BEGIN IMMEDIATE` SQLite transaction, rejecting `custom` demos with `409 custom_portfolio_not_dispatchable`) into real per-site `opsd_tasks` historical-replay rehearsal tasks (1/7/14/28 days) and track live site execution progress with strictly separated `expected` (locked estimate), `replay` (historical comparison, never credited), and `verified_actual` (comparable field M&V only) totals.
- In the local workbench (**Tasks → Portfolio optimizer**), operators can click any budget tier on the SVG frontier chart to recalculate, add/remove or batch-import custom multi-plant projects from CSV, export the full candidate audit table as UTF-8 CSV (`is_estimate=true`) or signed approval snapshot JSON, and jump directly from selected German sites to hourly schedules and task assignment.

```powershell
python -m pytest -q tests/test_portfolio_optimizer.py tests/test_opsd_portfolio_opt.py
python -m tools.verify_opsd_portfolio_opt_browser
```

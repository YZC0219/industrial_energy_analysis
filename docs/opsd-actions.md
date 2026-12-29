# 从移峰方案到整改核验

[在线历史对比](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&mode=auto&view=shift) · [English](#english) · [方案怎么算](opsd-shift.md) · [分派前比较方案](opsd-priorities.md)

**工厂 3 的方案预计省 5.83 元，后来省到了吗？** 公开电表记录了用电量，没记录工厂是否按方案调过设备。工作台把三组数分开显示。

| 2016 年 11 月 29 日，UTC | 结果 | 数字的来历 |
| --- | --- | --- |
| 方案预计收益 | 5.83 元 | 计划把 75.376611 kWh 移到其他时段，购电费从 2,228.03 元降到 2,222.20 元。全天电量不变 |
| 上周同日对比 | 多购 424 kWh，多付 486.16 元 | 11 月 22 日和 29 日实测购电量分别为 2,239.75 和 2,663.75 kWh。用同一套参考电价重算，分别为 2,502.39 和 2,988.55 元 |
| 现场实际收益 | 未核验 | 缺少执行凭据与现场工况记录。演练结束后也不会填入金额 |

## 选核验周期

有连续的现场记录时，选择[多日核验](opsd-periods.md)，按 7、14 或 28 天查看产量、气温和电价的影响。进入「整改台账 → 跨厂收益汇总」按实测日期核对收益。只有两天的记录时，用下文的「单日」选项。

## 在本地走一遍

按[本地试用](../README.md#本地试用)安装依赖，运行 `python -m apps.platform --demo`，然后打开[工厂 3 的移峰方案](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift)。在[多厂工作台](http://127.0.0.1:8020/opsd/?pillar=replay&site=industrial3&date=2016-11-29&forecast=auto&view=shift)也能找到同一份台账。

1. **分派**。检查逐时电量、电价和需要复核的时段，点「分派整改任务」。填记录人、负责人、完成期限、措施和原因。系统锁定本次预测、逐时安排、价格、约束和预计收益。换方案不会改动已派的任务。
2. **执行**。在「整改台账」按状态找回任务。点「开始执行」，可多次「补充执行记录」。现场任务完成时要填实施日和工单号或其他凭据。演练把方案日前一天标为模拟实施日。
3. **核验**。点「核验效果」再「预览对比」。查看前后购电量、最大小时平均功率、费用和逐小时明细。现场任务还要确认工况能否比较，填写依据并提交。工况不可比时保留读数和说明，实际收益留空。

**没有现场资料时选「历史演练」。** 单日演练使用方案日及前一周同一天的完整读数。多日演练跳过模拟实施日，再向前取 28 天作基准。遇到缺测或插补，请另选日期。GitHub Pages 只展示历史对比，所有任务和现场记录均留在本地服务。

## 单日现场记录怎么填

拿到对应电表的资料后选「现场核验 → 单日」。在分派时上传整改前的读数并注明来源，核验时上传整改后的读数。两个完整的 UTC 日必须属于同一块电表、相同的星期几。基准日早于实施日，观察日晚于实施日且早于今天。实施当天可能只有部分时段执行了措施，因此跳过。

下载当前表的空白 UTF-8 CSV。保留表头和预填的工厂、电表、小时。一天一份文件，共 24 行。`date_utc` 用 `YYYY-MM-DD`，`hour_utc` 为 0 到 23 的小时起点。`import_kwh` 填该小时的购电量，最多六位小数。`price_yuan_per_kwh` 填当时实际电价，单位为元/kWh，最多四位小数。`quality` 只接受 `measured`。缺失、插补、重复、跨日和跨表的读数均不能用于核验。

每笔日购电费按逐小时电量乘电价求和，最后四舍五入到分。差额统一用前减后。

- **电价影响**等于原基准日电费减去按观察日电价重算的基准日电费。
- **同价电费差额**等于重算后的基准日电费减去观察日电费。它和电价影响相加等于账单差额。
- **实际收益**只在现场核验人确认设备范围、产量和班次可比后记录，金额取同价电费差额，少购电量取两天实际购电量之差。负数表示增加，零表示没有变化，空值表示未认定。

举个**测试数据**的例子。两天分别购电 240 和 264 kWh，单价从 2 元降到 1 元。账单少了 216 元，但降价贡献了 240 元。按后一天的价格算，多用的 24 kWh 让费用增加了 24 元，核验结果为 **−24 元**。这里只比较两天的购电费。天气、产品结构、需量费和实施成本仍需另查，不能直接推算全年收益。

## English

[Open the online comparison](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&lang=en&view=shift) · [Open local tasks](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&lang=en&view=shift)

Site 3's November 29, 2016 plan would shift 75.376611 kWh and save **CNY 5.83** at the reference rates. Meter readings rose from 2,239.75 kWh on November 22 to 2,663.75 kWh on November 29. Pricing both days at the plan rates gives CNY 2,502.39 and CNY 2,988.55, an increase of **CNY 486.16**. The public archive has no implementation log. Actual savings stay blank.

After [local setup](../README.en.md#try-the-workbench), run `python -m apps.platform --demo`. Select **Load shifting → Assign task**. Review the flagged hours and enter the owner, due date, action and reason. The ledger freezes the forecast, schedule, constraints, prices and projected savings. Reopen **Tasks** for this meter, start work, add progress notes, mark implementation and preview the outcome. Each entry keeps the actor and UTC timestamp.

For [multi-day reviews](opsd-periods.md#english), choose 7, 14 or 28 days to adjust for production, weather and rates. Open **Tasks → Savings across sites** to compare confirmed savings by observation date. For the original workflow below, select **One day**.

- **Rehearsal** uses complete readings seven days apart. The changeover date is simulated. The online view only shows historical differences.
- **Field review** requires a baseline at assignment, implementation date and work order reference at completion, and a second full day for review. Download the current meter's blank UTF-8 CSV. Keep the header, site and meter. Use one row per UTC hour 0–23, date as `YYYY-MM-DD`, hourly imports in kWh (up to six decimals), rates in CNY/kWh (up to four decimals) and quality `measured`. Cite the source for each file. Both completed dates must share a weekday and fall strictly before and after the implementation day.
- **Actual savings** require a reviewer to confirm comparable equipment boundaries, output and shifts. Otherwise the review records only the comparison. Each bill rounds once to cents. Reprice the baseline at the later hourly rates and subtract the later bill to isolate the load change. The original baseline bill less the repriced baseline is the rate effect. A negative result means higher cost. Zero and unverified are distinct.

In a **synthetic test**, consumption rises from 240 to 264 kWh while the tariff falls from CNY 2 to CNY 1 per kWh. The bill falls by CNY 216, of which CNY 240 comes from the tariff. The same-rate result is **−CNY 24**. This single-day comparison relies on operator evidence. Weather, demand charges, production mix and implementation costs can still affect the outcome.

## 本地 API / Local API

`apps.platform:app` · `/api/v2/decisions/opsd/{site}` · `industrial1` / `industrial2` / `industrial3` · [OpenAPI](http://127.0.0.1:8020/decisions/docs)

| 方法 / Method | 路径 / Path | 用途 / Purpose |
| --- | --- | --- |
| POST | `/plan` | 重新计算方案，返回 `plan_token` 和历史对比 / Calculate a plan and return its fingerprint and replay |
| POST | `/priorities` | [比较同日方案](opsd-priorities.md)，返回 `priority_token` / [Compare same-day plans](opsd-priorities.md#english) |
| GET | `/measurement.csv` | 本表空白模板 / Blank template for this meter |
| GET | `/drivers.csv` | 多日工况模板 / Daily output and temperature template |
| GET, POST | `/tasks` | 查询台账，或用 `scenario`、`plan_token` 和分派信息建任务 / List tasks or assign a checked plan |
| GET | `/tasks/{id}` | 冻结方案、测量和记录 / Frozen plan, measurements and event history |
| POST | `/tasks/{id}/review` | 用 `revision` 预览，不入账 / Preview only, returning a `review_token` |
| POST | `/tasks/{id}/events` | 按版本记录操作 / Record `start`, `log`, `implement`, `review` or `cancel` |

从排序结果中选用方案后，分派请求会附带 `priority`。工作台重新计算各候选方案，确认所选方案仍符合条件，再把排序依据随任务保存。台账中的方案日预计省费和核验收益仍单独计算。原来的单方案分派流程可以照常使用。

When you select a ranked option, the assignment includes `priority`. The server recalculates the alternatives and stores the comparison only if the chosen plan still qualifies and matches. The ledger keeps the single-day estimate and verified savings separate. Direct assignment without a ranking remains available.

任务按 `ENERGY_DECISIONS_SITE` 和电表隔离。现场任务的同一基准结束日只能分派一次，演练可区分不同观察天数。取消后可重建。核验提交时重算数据并核对预览版本，同一电表同一观察日最多认领一次收益。默认本机模式由用户填写记录人，启用令牌后以登录身份为准。现场 CSV 的读数、来源和执行记录保存在本机任务库，导出公开页面时不读取它。

The local ledger is scoped by `ENERGY_DECISIONS_SITE` and meter. Field assignments are unique per baseline end date. Rehearsals also distinguish observation lengths. Cancellation retains history and permits reassignment. The server recomputes the preview at submission and credits each observation day at most once per meter. Token mode records the authenticated identity and restricts writes to administrators. The static export does not read the ledger.

```powershell
python -m pytest -q tests/test_grid_review.py tests/test_opsd_tasks.py tests/test_opsd_plans.py
python -m tools.verify_opsd_tasks_browser
python -m tools.audit_opsd_plans
```

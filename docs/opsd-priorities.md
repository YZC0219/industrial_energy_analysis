# 节能方案怎么排，先核对哪一个？

[打开工厂 3 的排序](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&mode=auto&view=shift&priority=1) · [English](#english) · [移峰计算](opsd-shift.md) · [分派与核验](opsd-actions.md)

## 同样是移峰，为什么先看 10% 留余量？

2016 年 11 月 29 日是周二。工厂 3 的购电预测在 11 月 27 日确定。要比较五种调度方案，可以先问两个问题。按这一天的负荷和电价重复执行，扣掉费用后还剩多少钱？如果负荷像前四个周二那样变化，有多少小时需要重新核对？

下表采用同一组**示例条件**。每个方案一次投入 6 元，每次执行花 0.50 元，试算 12 次。最多接受 24 个需复核小时，要求在 6 次以内回本。德国电表配奥地利日前参考价，成本、停机条件和筛选上限都需要用现场资料核实。

| 候选方案 | 单次预计省费 | 12 次预计净收益 | 回本次数 | 需复核小时 | 结论 |
| --- | ---: | ---: | ---: | ---: | --- |
| 10% 留余量 | 3.28 元 | 27.36 元 | 3 | 8 / 96 | 优先核对 |
| 20% | 9.88 元 | 106.56 元 | 1 | 63 / 96 | 复核时数超限 |
| 10% 加停机 1 kW | 9.13 元 | 97.56 元 | 1 | 66 / 96 | 超限，停机待确认 |
| 10% | 5.83 元 | 57.96 元 | 2 | 66 / 96 | 复核时数超限 |
| 5% | 3.26 元 | 27.12 元 | 3 | 66 / 96 | 复核时数超限 |

留余量方案每次结余 3.28 − 0.50 = **2.78 元**。两次只能收回 5.56 元，到第三次才能覆盖 6 元投入。12 次预计净收益为 2.78 × 12 − 6 = **27.36 元**。如果每月有两次相同条件的执行机会，预计第二个月回本。没有排班依据就只看次数。

## 在本地试着改一个条件

1. 在仓库根目录运行 `python -m apps.platform --demo`，打开[决策工作台](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift&priority=1)。也可以从「真实工厂 → 移峰节电 → 方案优先级」进入。
2. 点「调整成本和条件」。沿用示例成本，把复核上限从 24 改到 63，重新排序。20% 方案刚好达标，排到第一。放宽筛选条件没有改变设备的实际能力。
3. 取消勾选「沿用示例成本」，逐项填入一次投入和每次执行成本。可以把改造支出列入一次投入，把每次增加的人工和启停费用列入执行成本。空白表示未知，只有确认无新增费用时才填 0。需要停机的方案，还要单独确认设备能停、无需补产。
4. 点「选用」检查逐小时计划。分派时保存比较依据。「查看」可以检查被筛掉的方案，不会给它附上推荐名次。换工厂、日期、预测模式或重新输入约束后，按新条件重新比较。页面链接不携带录入的成本和电价。

自定义方案保留分段、功率上限、停机时段、停机功率和已选的留余量要求。工作台在这些限制内生成可行的对照选项，包含较低的可调比例，必要时也比较加上余量的结果。互斥方案只能选其一，各行收益不能相加。

## 复核小时怎么看？

展开「怎么算，哪些小时需要复核？」。对每个方案，把预测计划每小时的增减量原样加到此前四个同星期几的实测负荷上，检查停机功率、可调电量和小时平均功率上限。同一小时触发多项也只计一次，另列调整前本来就超过上限的小时数。

工厂 3 的留余量方案在 11 月 22、15、8、1 日分别需要核对 **7、0、1、0** 个小时。这 8 个小时都涉及功率上限。四个参考日也参与构造预测曲线，这项检查衡量方案对负荷变化的适应程度，不能由此推断故障概率。11 月 29 日当天的实测只用于事后复核，留余量方案在那一天有 11 个小时需调整。两个数字对应的时间范围不同。

## 排序和入账

- 先筛查可行性、成本完整性、正净收益、停机确认、回收期和复核时数。通过的方案按预计净收益从高到低排。并列时先比复核小时，再比回本次数和一次投入，越少越优先。仍然相同则按方案编号展示。条件不满足可以没有推荐。
- 单次省费沿用[逐时电费口径](opsd-shift.md)。账单在整天汇总后舍入到分，费用计算以分为单位。单次结余不为正时没有可用的回收期。正结余且无一次投入时记为 0 次。填写每月执行次数后，只对试算期内能收回的一次投入显示回本月份。
- [任务台账](opsd-actions.md)只把所选方案的单日预计省费记入预计项。12 次净收益留在方案比较里。实际收益要看执行记录和[整改前后观测](opsd-periods.md)。公开页面只展示示例，无法提交现场记录。

## English

[Compare five alternatives on Site 3](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&mode=auto&view=shift&priority=1&lang=en) · [Shift method](opsd-shift.md#english) · [Task ledger](opsd-actions.md#english)

### Why start with the buffered 10% plan?

The forecast for Tuesday, November 29, 2016 was frozen on November 27. The example pairs a German industrial meter with Austrian day-ahead reference prices. Assume CNY 6 upfront, CNY 0.50 per execution, 12 comparable runs, payback within six runs and up to 24 flagged hours. These costs and limits are illustrative.

A 20% shift projects **CNY 9.88** in bill savings per run, but 63 of 96 historical hours need review. The buffered 10% option projects **CNY 3.28** and flags eight hours. Its contribution per run is CNY 2.78 after costs. Two runs recover CNY 5.56, so the CNY 6 outlay is recovered on the third run. Twelve runs give **CNY 27.36 net**. With two comparable runs per month, that would mean payback in month two. Leave the cadence blank to see only the run count.

### Try a different policy

Run `python -m apps.platform --demo` and open [Plan priorities in the local workbench](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift&priority=1&lang=en). Choose **Edit costs and limits**. Keep example costs, raise the review limit to 63 and recalculate. The 20% plan now comes first. Its physical constraints are unchanged.

Clear **Keep example costs** to enter each option’s upfront and recurring costs. Leave unknown amounts blank. Enter zero only for known zero costs. Confirm that any shutdown needs no catch-up production. Custom alternatives preserve the time window, cap, shutdown and existing buffer, and never increase the flexible share.

### Read the evidence

Apply each fixed hourly change to the previous four matching weekdays. Check idle load, flexibility and the hourly cap. Count each flagged hour once. The breakdown also shows pre-existing cap breaches. The buffered option flags 7, 0, 1 and 0 hours on November 22, 15, 8 and 1. These readings also shape the forecast. This is an in-sample stress check. The 11 flagged hours on November 29 come from a separate retrospective check.

Only feasible plans with known costs, positive projected net savings, confirmed shutdowns where needed and both limits satisfied receive ranks. Sort by highest net savings. Break ties by fewer flagged hours, quicker recovery, lower upfront costs, then option ID. If no option qualifies, the workbench says so. Alternative plans are mutually exclusive.

Daily bills round once to cents. Net savings equal (bill savings per run − recurring cost) × comparable runs − upfront cost. A non-positive contribution cannot repay an investment. For a positive contribution, round the payback up to whole runs. Zero upfront cost requires zero runs. A payback month appears only if a positive investment is recovered inside the chosen horizon and monthly cadence is known.

**Select** opens the schedule and carries the comparison into assignment. **View** lets you inspect an excluded option. Assignment preserves the comparison separately. The ledger still counts only the selected day’s gross estimate. [Verified savings](opsd-periods.md#english) depend on implementation and measured outcomes. Public Pages exposes examples only.

## 接口与复算 / API and verification

`POST /api/v2/decisions/opsd/industrial3/priorities`

```json
{
  "scenario": {"date_utc": "2016-11-29", "mode": "auto"},
  "terms": {
    "runs": 12,
    "max_payback_runs": 6,
    "runs_per_month": 2,
    "max_review_hours": 24,
    "costs": {
      "reserve": {"upfront_yuan": 6, "per_run_yuan": 0.50},
      "20": {"upfront_yuan": 6, "per_run_yuan": 0.50}
    }
  }
}
```

- 省略 `terms` 可复现公开示例。只改筛选条件时可用 `"costs": "example"`。传入成本字典时，缺项不会自动填零。非默认设备限制需设 `"custom": true`。停机确认字段是各方案成本项内的 `confirm_idle`。
- Omit `terms` for the published example. Use `"costs": "example"` to change the policy with the same assumptions. A map leaves omitted options uncosted. Set `"custom": true` for custom operating limits and use `confirm_idle` per option for a confirmed shutdown.
- `recommended` 给出首选编号或 `null`。分派时可附上 `priority`，包含原请求 `request`、所选 `key` 与 `priority_token`。服务端重算并核对方案和名次，条件变化时拒绝沿用旧结果。
- `recommended` is an option ID or `null`. The optional assignment field `priority` carries the original `request`, selected `key` and `priority_token`. The server recalculates the comparison and checks the chosen plan before saving.

| 工厂 / Site | 比较组 / Comparisons | 可行方案 / Feasible options | 有首选 / With a choice | 无首选 / No choice |
| --- | ---: | ---: | ---: | ---: |
| industrial1 | 940 | 4,700 | 404 | 536 |
| industrial2 | 705 | 3,411 | 0 | 705 |
| industrial3 | 686 | 3,430 | 520 | 166 |

按电表、日期和预测模式计数。自动选模与四周中位数相同时，共用一份结果。工厂 2 的纯移峰方案中，复核时数达标的单次最多省 0.27 元，低于示例执行成本 0.50 元。替换为实际成本后应重新计算。

Counts are per meter, date and distinct forecast policy. When auto-selection picks the four-week median, both views share one result. On Site 2 the best shift-only saving within the review limit is CNY 0.27 per run, below the illustrative CNY 0.50 running cost. Recalculate with site-specific costs.

以下示例使用新建的导出目录。Use a new output directory for each export.

```powershell
python -m pytest -q tests/test_plan_priority.py tests/test_opsd_priorities.py tests/test_opsd_workbench.py tests/test_opsd_periods.py
python -m tools.verify_opsd_priority_browser
python -m tools.export_opsd_page --output-dir tmp/priority-demo
python -m tools.audit_opsd_plans --public-dir tmp/priority-demo
python -m tools.audit_opsd_priorities --public-dir tmp/priority-demo
```

# 德国工厂的移峰节电试算

[打开工厂 3](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&view=shift) · [English](#english) · [数据出处与价格复现](../examples/opsd/README.md) · [选模与归因](opsd-models.md) · [方案优先级](opsd-priorities.md) · [分派、执行与效果核验](opsd-actions.md)

## 先看 2016 年 11 月 29 日

11 月 27 日，工厂 3 选定岭回归模型，预测周二要从电网购入 1,997.722 kWh。按前四个周二的小时分布摊开，用当天的逐时参考价算下来，原计划要花 2,228.03 元。

选「10%」，最大一笔会把 15 时的 8.010 kWh 移到 17 时，单价从 1.2012 降到 1.1466 元/kWh。展开「逐笔移峰」能看到另外 18 笔。只要把每笔移出的量加起来，就能核对全天转移了多少电。

| 可调假设 | 转移 kWh | 少购 kWh | 预计电费（元） | 预计少付（元） | 需复核小时 |
|---|---:|---:|---:|---:|---:|
| 5% | 39.869 | 0 | 2,224.77 | 3.26 | 21 |
| 10% | 75.377 | 0 | 2,222.20 | 5.83 | 21 |
| 20% | 134.666 | 0 | 2,218.15 | 9.88 | 21 |
| [10% 留余量](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&view=shift&scenario=reserve) | 46.825 | 0 | 2,224.75 | 3.28 | 11 |
| [10% 且假设可停 1 kW](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&view=shift&scenario=idle) | 75.377 | 3 | 2,218.90 | 9.13 | 21 |

**为什么要看最后一列？** 当天实测购电量高于预测。常规 10% 方案有 10 个小时的可调量不足，还有 11 个小时按实测加上计划变化后超过了功率上限。留余量后，前一类问题消失，后一类仍需现场核对。选左侧另一天或切换四周基准，可以观察同一套条件的变化。

表中时段均按 UTC。只移峰时，全天电量守恒。最后一行额外假定 18 时至 21 时有 1 kW 负荷可以完全停用，之后无需补产。只有这项假设成立，才会少购 3 kWh。总表不能证明哪台机器可以停。以上金额是历史情景估算，现场节能量还需生产记录与实施后的计量结果。

## 电价和调整范围

1. 购电量来自德国康斯坦茨的三块 OPSD 工业总表。模型在每周日确定下一周的日预测。取此前四个相同星期几各小时的购电量之和作为权重，把日预测分到 24 小时。参考日缺失或含插补时暂停试算。预测分配保留到百万分之一 kWh，余数按小数部分从大到小分配，同值优先较早时段。
2. 电表覆盖时段内，源文件的 `DE_LU_price_day_ahead` 没有报价。沿用项目的奥地利日前参考价和固定汇率假设，按小时计算 `max(0.02, AT_price_day_ahead / 1000 + 0.10) × 7.80`，结果为元/kWh，保留四位小数。它代表用来比较时段的价格情景，工厂合同价可在本地另填。2016-03-27 和 2017-03-26 都缺少 UTC 02 时和 03 时的报价。缺价时必须补齐全日价格才能计算。
3. 先扣除明确可停的负荷。剩余负荷乘以可调比例，就是每小时允许上下调整的最大电量。每个整点时段长一小时，时段电量的 kWh 数值等于该小时的平均功率 kW 数值。所有时段都受预测峰值和用户给定上限中较小者约束。停机时段不接收其他时段移来的电量。
4. 从 UTC 零时起按 6 小时分段，本地可改为 3、6、8、12、24 小时。每段内先保留不可调的部分，再按价格从低到高填入剩余电量。同价优先保留原有时段。每段调整前后的电量之差只能来自停机。若无法同时满足上限和电量平衡，工作台提示无解。强制降峰可能增支。
5. 留余量时，再取四个参考日同一小时的最小可调量作为约束。能移入的量还要看四天中负荷最高那天留下的空间。求解结束后才用目标日的实测读数检查停机量、可调比例和功率上限。一个小时有多项问题只计一次。当日缺测或有插补时，工作台只显示预测方案，明确提示无法复核。
6. 分别汇总原计划、扣除停机后的计划、最终计划的逐时电费，每份账单四舍五入到分。相邻两笔账单相减，依次得到停机和移峰的省费。未包含需量费、设备启停成本、工序先后与生产损失。站点总表也无法分辨现场自发自用电量。

## 同一批实测数据上的比较

三家工厂合计 1,636 个工厂日，1,378 个能生成参考价方案，其中 1,356 个有完整且无插补的当天读数。下表固定使用每周自动选模、6 小时分段、10% 可调上限，不假设停机。两种方案使用相同的日期，每个工厂日只计一次。

| 工厂 | 可复核天数 | 常规需复核小时 | 留余量需复核小时 | 常规整日符合约束 | 留余量整日符合约束 |
|---|---:|---:|---:|---:|---:|
| 1 | 502 | 5,746 | 2,406 | 10 | 60 |
| 2 | 439 | 6,292 | 2,168 | 0 | 30 |
| 3 | 415 | 5,217 | 2,731 | 0 | 55 |
| 合计 | 1,356 | 17,255 | 7,305 | 10 | 145 |

留余量减少了冲突，也缩小了可以移峰的范围。两种方案的预计省费合计分别为 3,068.42 元和 1,716.53 元，包括存在冲突的日期。只有 145 个工厂日的留余量方案在实测复核中整天都满足约束。核对当天负荷、产线可调量和合同限额后再考虑执行。

## English

[Try the English example](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&lang=en&view=shift) · [Buffered plan](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&lang=en&view=shift&scenario=reserve)

For November 29, 2016, Site 3's weekly ridge model forecast 1,997.722 kWh of grid purchases. With 10% flexibility and six-hour windows, 19 transfers move 75.377 kWh. The largest moves 8.010 kWh from 15:00 to 17:00 UTC. The projected bill drops from CNY 2,228.03 to CNY 2,222.20 with the same energy. Assuming a verified 1 kW idle load can be switched off from 18:00 to 21:00 with no catch-up work would avoid 3 kWh and bring combined savings to CNY 9.13.

The Sunday forecast is allocated by pooling four earlier matching weekdays. Missing or estimated history blocks planning. The reference scenario pairs German meter data with Austrian day-ahead prices from [OPSD Time series](https://data.open-power-system-data.org/time_series/2020-10-06/). DE_LU quotes are absent for this period. Each price in CNY/kWh is `max(0.02, EUR/MWh / 1000 + 0.10) × 7.80` rounded to four decimals. Both 2016-03-27 and 2017-03-26 lack the 02:00 and 03:00 UTC quotes. A full set of custom prices can replace the reference rates locally.

Each window conserves energy after optional curtailment. The solver fills cheaper hours first within the flexible share of remaining load. It preserves existing load when rates tie, prevents refilling shutdown hours and respects the lower of the forecast peak and the supplied hourly mean power cap. Each daily bill is rounded to cents before subtraction. A tighter cap can raise costs. The simulation excludes demand charges, start-up costs and production constraints.

The buffered option also limits transfers by the minimum flexibility and spare capacity across the four historical profiles. Actual readings are used only to check the frozen plan. Of 1,378 eligible site-days, 1,356 have complete, unestimated readings. With 10% flexibility, the buffer reduces flagged hours from 17,255 to 7,305. Only 145 buffered site-days pass every hourly check. These are retrospective scenarios. Field savings require operational approval, site tariffs and post-change measurements.

## 本地试算与复现 / Local API and verification

启动 `python -m apps.platform --demo` 后，在[本地工作台](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&view=shift)选择「自定义」。页面接受按 UTC 排列的 24 个电价，允许用逗号、空格或换行分隔。价格范围是 0–1000 元/kWh。预设方案可以分享链接。切换日期或工厂会清空自定义输入。确认分派后，这份方案的电价、停机条件和预计收益随任务保存在本地。

[Compare costs, payback and review hours](opsd-priorities.md#english) before you decide. To keep the plan, [assign it to a task](opsd-actions.md#english). Assignment freezes the prices, constraints and estimate in the local ledger.

The local endpoint accepts the same meter-viewing permissions as the replay. Choose `industrial1`, `industrial2` or `industrial3`. Supply the UTC date, `auto` or `baseline`, and optional limits. The server loads the forecast. It writes no tasks, tariffs or meter records. Optional `prices_yuan_per_kwh` must contain exactly 24 numbers in UTC order, each from 0 to 1000 with at most four decimals. Omit it to use the reference rates.

```powershell
$body = @{
  date_utc = '2016-11-29'
  mode = 'auto'
  flex_pct = 10
  block_hours = 6
  reserve = $false
  idle_kw = 5
  idle_start = 18
  idle_end = 21
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8020/api/v2/decisions/opsd/industrial3/plan' -ContentType 'application/json' -Body $body
```

这个例子假定可停 5 kW 三小时，预计少购 15 kWh，省费 22.36 元。返回的 `moves` 每条按移出小时、移入小时、电量排列。`review_count` 为空表示当天缺少可靠实测。`409` 表示参考资料不足或试算约束不可行，`422` 表示输入不合法。

The example would avoid 15 kWh and save CNY 22.36 under the stated shutdown assumption. Each `moves` entry contains the source hour, destination hour and kWh. A null `review_count` means the day could not be checked. The endpoint returns `409` for missing evidence or infeasible constraints and `422` for invalid inputs.

在项目根目录执行。导出时选择新目录。Run in the repository root and use a fresh export directory.

```powershell
python -m pytest -q tests/test_grid_shift.py tests/test_opsd_plans.py tests/test_opsd_workbench.py tests/test_workspace_access.py
python -m tools.export_opsd_page --output-dir tmp/shift-preview
python -m tools.audit_opsd_plans --public-dir tmp/shift-preview
python -m tools.verify_shift_browser
```

# 多日效果核验与跨厂收益

[English](#english) · [打开 7 天演练](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-03-12&mode=auto&view=shift) · [任务分派与执行](opsd-actions.md) · [公开数据来源](../examples/opsd/README.md)

## 这周少买了电，有多少能算到整改上？

先看[工厂 3 的历史读数](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-03-12&view=shift)。在「移峰节电」中展开「多日核验演练」，选择 7 天。工作台用 2016-02-12 到 03-10 的四周记录算出每个星期几通常会买多少电，跳过模拟实施日 03-11，再观察 03-12 到 03-18。

| 7 天合计 | kWh | 怎么理解 |
| --- | ---: | --- |
| 按星期匹配的基准 | 12,910.375 | 用此前四个星期六的均值对比这个星期六，其余六天同理 |
| 实测购电量 | 12,650.875 | 只看电网购入量，分表不叠加 |
| 原始差额 | 259.500 | 基准减实测 |
| 开工强度影响 | −488.409660 | 机器负荷变化会让预计购电量增加 |
| 气温影响 | +185.717223 | 气温变化会让预计购电量减少 |
| 校正后基准 | 13,213.067437 | 按观察期的开工强度和气温估计购电量 |
| 校正后差额 | 562.192437 | 校正后基准减实测 |

三项相加可以对账，`−488.409660 + 185.717223 + 562.192437 = 259.500`。不过该 7 天窗口的日均净差额绝对值为 `80.313 kWh`，低于基准留出周日均绝对误差（MAE）`108.313 kWh`，页面会直接提示核对班次和设备记录（不能仅凭该差额认定节电）；切到 14 天时日均差额为 `111.064 kWh` 超过历史误差；改为 28 天时负荷和气温超出了基准期范围，界面会保留原始对比，校正值显示为横线。

工厂 3 只有五路机器分表的电量可用来估计开工强度。工厂 1、2 没有可用的生产记录，只做气温校正。三家都使用康斯坦茨的 [Open-Meteo ERA5 日均气温](../examples/opsd/README.md#utc-weather)，日期按 UTC 对齐。公开数据没有对应工单，**演练一律不计实际收益**。现场核验使用上传的真实产量、当地日均气温和电价，不自动套用这些公开数据。

## 用现场资料核验

按[本地试用](../README.md#本地试用)启动，进入「真实工厂 → 移峰节电」。选定电表和方案，点击「分派整改任务」。

1. 选择「现场核验」。默认观察 7 天，也可以选 14 或 28 天。单日仍用[上一版的同星期、同价对比](opsd-actions.md)。预计收益始终对应方案当天。
2. 下载两份 UTF-8 CSV 模板。填写起始日可自动生成日期。分派时上传连续 28、56 或 84 个完整 UTC 日的基准记录，并分别填写来源。分派时锁定基准数据、校正模型和方案。
3. 执行后记录工单号、实施日和执行说明。实施日要晚于整个基准期。核验时上传实施日之后连续的 7、14 或 28 个完整 UTC 日，天数按分派时的选择。实施日和今天都不进观察期。
4. 预览曲线、逐日明细和模型误差。核对设备范围、生产单位、班次、产品结构以及是否有其他同期改造。记录判断依据，确认可比后才能计入实际收益。模型没有通过检查或工况不可比时仍可保留对比和备注。

| 文件 | 每日行数 | 必填字段 |
| --- | ---: | --- |
| 逐时读数 | 24 | `site,meter,date_utc,hour_utc,import_kwh,price_yuan_per_kwh,quality` |
| 每日工况 | 1 | `site,meter,date_utc,production,unit,mean_temp_c,quality` |

两表电表、日期集合必须一致，日期采用 `YYYY-MM-DD`，质量列填 `measured`。小时从 0 到 23，购电量用 kWh，价格用元/kWh，分别最多六位和四位小数。产量必须非负，最多六位小数。前后两期的单位要一致，例如 `t`、`件` 或 `m²`。日均温用 °C，范围 −90 至 60，最多三位小数。不要把本地自然日直接标为 UTC 日。缺测或有插补的日子不可当作完整实测日。

## 计算与入账

- **只用基准期拟合。** [模型](../domain/energy/grid_adjustment.py)按星期几分别估计日购电基准。在组内用线性最小二乘估计产量、采暖度日 `max(18 − T, 0)`、制冷度日 `max(T − 18, 0)` 的影响。用观察日工况相对基准期同一星期几均值的变化量做校正。18 °C 是当前模型的固定假设。
- **先检验能否用，再对比日均误差。** 基准期最后 7 天单独验证。WAPE 为绝对误差之和除以实测购电总量，要不高于 20%，也不能比仅按星期匹配更差。通过对照后使用整个基准期的系数，并把校正后日均净差额绝对值（`|Δ| / N`）与留出周日均绝对误差（MAE）并排展示：当 `0 < MAE` 且日均差额不超过 MAE 时给出复查提示（纯移峰省钱、电量不变时提醒另看逐时电价）。验证周全零、因素无法分离、标准化矩阵条件数超过 100、产量系数显著为负、未能验证的变化都禁止计入。任一观察日越界、缺少可用系数或产生无效基准，整期不出校正值。
- **按日分解电费。** [计算器](../domain/energy/grid_window.py)先取同星期几的基准平均账单 B，再按观察日逐时价格重算为 R，依次调整产量得到 P、调整气温得到 C，实测费用为 A。校正保持基准小时占比，分配到百万分之一 kWh，逐日合计电费后取到分。`B − A = (B − R) + (R − P) + (P − C) + (C − A)`，右侧依次是电价、产量、气温和校正后差额。
- **核验人决定能否认定。** 现场确认后按 `Σ(C − A)` 记录购电费收益。少购电量按校正基准与实测的差计算。移峰可能只省钱，电量不变。口径不含需量费、改造成本和其他能源。现场班次或负荷形状变化很大时，要检查逐时记录，必要时只保留对比。

在「整改台账 → 跨厂收益汇总」查看三块工业购电总表。日期筛选包含起止日，只累计落在范围内的实测日。每块表每天最多计一次，重叠会整笔拒绝。单日同价与多日校正分列，负值计入净额，零代表没有变化，横线代表无核验值。预计收益按全部未取消现场任务各取一个方案日，单独列出，不受实测日期筛选影响。演练、取消和模拟工厂数据不参与收益合计。展开「查看实测日明细」可下载当前筛选范围的 CSV，每块表每天一行，不含人员、工单原文或预计金额。

## English

[Open the seven-day example](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-03-12&mode=auto&view=shift&lang=en) · [Assign and complete a task](opsd-actions.md#english) · [Weather provenance](../examples/opsd/README.md#utc-weather)

### What changed at Site 3?

Open **Load shifting → Multi-day review**. The four weeks from February 12 through March 10, 2016 supply the weekday averages. March 11 is a simulated changeover. From March 12 through March 18 the meter recorded 12,650.875 kWh against 12,910.375 kWh on the matched baseline. The raw gap is 259.500 kWh.

Higher machine activity contributed −488.409660 kWh to that gap and temperature contributed +185.717223 kWh. The resulting baseline of 13,213.067437 kWh leaves an adjusted gap of **562.192437 kWh**. Its daily magnitude (`80.313 kWh`) still falls within the holdout week's mean absolute error (`108.313 kWh`), so the workbench flags it for shift and equipment checks rather than treating it as proof of savings. Switching to 14 days yields `111.064 kWh/day`, above the holdout MAE, while switching to 28 days pushes both activity and temperature outside the training range so only unadjusted readings remain available.

Five machine meters serve as an activity proxy at Site 3. Sites 1 and 2 have weather-only comparisons. UTC mean temperatures come from Open-Meteo ERA5 near Konstanz. The public archive has no implementation records. **Rehearsals never earn savings credit.**

### Review a field task

1. [Run the local workbench](../README.en.md#try-the-workbench). Open **Real sites → Load shifting → Assign task → Field review**. The form defaults to 7 days and also offers 14, 28 or the original one-day same-weekday check.
2. Download the two UTF-8 CSV templates. Supply 28, 56 or 84 consecutive completed UTC days and the source of each file. Assignment freezes these records, the fitted model and the plan.
3. Record implementation after the baseline ends, including the work order. Upload the selected number of consecutive full days strictly after implementation and before today. The two CSVs must cover exactly the same meter and dates.
4. Inspect the chart, daily breakdown and holdout error. Check the equipment boundary, product mix, shifts, output units and other interventions. Record the reason for your assessment. If the periods are incomparable or the model fails, save the comparison without credit.

Meter CSV columns are `site,meter,date_utc,hour_utc,import_kwh,price_yuan_per_kwh,quality`. Enter hours 0–23 once per day, nonnegative imports in kWh to six decimals and actual CNY/kWh rates to four. Daily conditions use `site,meter,date_utc,production,unit,mean_temp_c,quality`. Use nonnegative measured output to six decimals in one consistent unit, such as `t` or `m²`, and a daily mean from −90 to 60 °C to three decimals. Use `YYYY-MM-DD` and mark actual readings `measured`. Field reviews use the uploaded records only.

### Reconcile the result

The [baseline model](../domain/energy/grid_adjustment.py) fits separate weekday intercepts and linear effects for output, heating degrees `max(18 − T, 0)` and cooling degrees `max(T − 18, 0)`. The 18 °C balance point is a modeling assumption. The last seven baseline days test the fit before refitting on the full baseline. WAPE divides total absolute error by total observed imports. It must be at most 20% and no worse than weekday means alone. Valid reviews also display the absolute adjusted net gap per day alongside the holdout MAE (`holdout_mae_kwh`) and flag `within_error` whenever `0 < MAE` and the daily gap does not exceed MAE, while keeping hourly tariff-shift savings separate from kWh changes. Zero holdout imports, confounded or untested drivers, a scaled condition number over 100, a negative production slope beyond numerical tolerance, out-of-range conditions or invalid profiles block credit for the entire period.

For each observed day, [the calculator](../domain/energy/grid_window.py) starts with the weekday mean bill B. It applies observed hourly rates to get R, adjusts output to get P, then adjusts temperature to get C. A is the metered bill. The baseline hourly shape is preserved to one millionth of a kWh and each daily bill rounds to cents.

`B − A = (B − R) + (R − P) + (P − C) + (C − A)` separates rate, output and weather effects from the adjusted gap. After human confirmation, `Σ(C − A)` is credited as the change in energy charges. A load shift can save money without reducing imports. Demand charges, capital costs and other fuels are outside this measure.

**Tasks → Savings across sites** totals confirmed field results from the three industrial meters. Inclusive UTC date filters apply to observation days, even inside a longer review. Each meter-day may be credited once. An overlap rejects the entire submission. One-day and adjusted multi-day results have separate subtotals. Losses reduce the net. Zero means no change and a dash means no confirmed value. Estimated savings count one plan day per non-cancelled field task across all dates. Rehearsals and the simulated factory stay separate. Expand **Observation details** to export the selected days as CSV. Each row covers one meter-day without staff names, work order text or estimated amounts.

## 本地接口与复核 / Local API and checks

| 请求 / Request | 用途 / Purpose |
| --- | --- |
| `GET /api/v2/decisions/opsd/{site}/measurement.csv?days=28&start=2025-01-06` | 逐时模板 / Hourly template |
| `GET /api/v2/decisions/opsd/{site}/drivers.csv?days=28&start=2025-01-06` | 每日工况模板 / Daily conditions template |
| `GET /api/v2/decisions/opsd/portfolio/summary?start=2025-02-10&end=2025-02-16` | 首尾可选，含两端 / Optional inclusive bounds |
| `GET /opsd/{site}.reviews.json` | 仅公开窗口 / Historical windows only |

沿用[任务接口](opsd-actions.md)。创建时用 `window_days` 指定 7、14 或 28，省略时为 1。多日的 `baseline` 和 `after` 都用下列字段。演练不上传资料。预览得到 `review_token`，提交时重新校验数据与任务版本。

Use the [task endpoints](opsd-actions.md#english) with `window_days` set to 7, 14 or 28. Omission preserves the legacy value 1. Multi-day field evidence uses this shape for both `baseline` and `after`. Rehearsals reject uploads. Submit the preview's `review_token` with the same evidence and revision.

```json
{
  "source": "meter export ID",
  "csv": "hourly CSV text",
  "drivers": {
    "source": "production and weather log ID",
    "csv": "daily CSV text"
  }
}
```

```powershell
python -m pytest -q tests/test_grid_window.py tests/test_opsd_periods.py tests/test_opsd_tasks.py tests/test_opsd_workbench.py
python -m tools.verify_opsd_periods_browser
python -m tools.export_opsd_page --output-dir tmp/period-audit
python -m tools.audit_opsd_periods --public-dir tmp/period-audit
```

导出时选一个新目录。当前快照共 3,612 个重叠历史窗口，其中 429 个满足校正条件。核对脚本直接从三份 UTC 数据表重算，不读取现场台账。

Choose a fresh export directory. Of 3,612 overlapping historical windows, 429 support adjustment. The audit reads three UTC tables and independently fits weekday intercepts without opening the field ledger.

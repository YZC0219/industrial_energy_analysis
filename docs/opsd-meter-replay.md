# 四周基准回放 · 三家工厂每天从电网买多少电？

[在线查看工厂 1](https://yzc0219.github.io/industrial_energy_analysis/opsd/?mode=baseline&site=industrial1&date=2016-07-21) · [English](#english) · [回到工作台说明](工业能源智能决策平台.md)

工作台默认按周选模。下文使用「四周基准」复查原有结果。[查看新版多模型回测与异常归因](opsd-models.md)。

打开 2016 年 7 月 21 日，先看日曲线，再看小时图。这两张图用的参照不同。

- **当天比预测高多少？** 工厂 1 买了 2,125.844 kWh。按此前四个星期四的中位数，预计只需要 359.000 kWh，相差 1,766.844 kWh。展开「预测依据」，能看到有两个参考日涉及插补。
- **和上周相比，哪个时段变化最大？** 上周四已经买了 1,768.437 kWh。两天差了 357.407 kWh，差得最多的是 18:00–19:00 UTC，这一小时多了 56.555 kWh。这是两天实际读数之差，不能把它当成一小时的预测误差。

试着把日期范围切到「完整历史」，看看上周的用量是偶然升高，还是连续几周都高。再把筛选项改成「未通过对账」或「涉及插补」，核对原始读数的质量。数据只能告诉我们何时购电变了。要分清是增产、停机、光伏出力变化还是计量问题，还要看现场记录。

## 两种预测，哪一种更准？

每周日结束后，按目标日前 7、14、21、28 天的购电量取中位数，给下周一到周日各做一个预测。四天缺任何一天就留空。比较时只选两种方法都有预测、且当天有有效读数的日期。表中的平均绝对误差（MAE）越小越准，单位是 kWh。

| 工厂 / Site | 有效日 / Valid | 评分日 / Scored | 四周中位数 MAE / Median | 上周同期 MAE / Last week | 可筛查日 / Screened | 偏高 / High | 偏低 / Low |
|---|---:|---:|---:|---:|---:|---:|---:|
| industrial1 | 683 | 655 | 132.006 | **103.864** | 627 | 36 | 12 |
| industrial2 | 469 | 441 | **9.600** | 9.941 | 413 | 20 | 7 |
| industrial3 | 477 | 449 | **276.781** | 307.038 | 421 | 12 | 20 |

工厂 1 直接看上周更准，另外两家用四周中位数误差更小。工作台始终显示这两种结果，方便查到差异从哪天开始。

## 哪些日期值得查？

1. **先对表。** 每家只取电网购电总表，按 UTC 的两个午夜划分一天。分钟差分遇缺测、计数器倒退、单分钟超过 50 kWh 或小时加总与午夜差值不符，当天停用。真实零值保留。1,636 个表日中有 7 个未通过，剩下 1,629 个有效表日。
2. **再比较。** 有 1,545 个表日可以评分。每天结束后，取此前 56 个自然日的绝对误差，至少有 28 个有效值才计算第 95 百分位。当天的误差不参与当天阈值计算。1,461 个表日有足够历史可供筛查。
3. **最后查证。** 当天绝对误差严格超过阈值才标记。共 107 个待查日，其中 68 个偏高、39 个偏低。有 3 个待查日的历史阈值为零，微小偏差也会触发，优先核对历史读数。橙色短线标出涉及发布方插补读数的小时。这里没有设备故障标签。

## 本地复现 / Run locally

主线自带[购电总表和辅助电表的小时汇总](../examples/opsd/README.md)。用 Python 3.12 或 3.13 在仓库根目录运行。Windows 安装依赖后也可以双击 [start_decisions.cmd](../start_decisions.cmd)。

```powershell
python -m pip install -e ".[extensions]"
python -m apps.platform --demo
```

在[本地工作台](http://127.0.0.1:8020/decisions)顶部切换到[真实工厂](http://127.0.0.1:8020/decisions?source=opsd&mode=baseline&site=industrial1&date=2016-07-21)，进入「移峰节电」就能[分派任务和复核效果](opsd-actions.md)。公开电表始终只读，台账保存在本地服务。

- `GET /api/v2/decisions/opsd/{site}` 支持 [industrial1](http://127.0.0.1:8020/api/v2/decisions/opsd/industrial1)、[industrial2](http://127.0.0.1:8020/api/v2/decisions/opsd/industrial2)、[industrial3](http://127.0.0.1:8020/api/v2/decisions/opsd/industrial3)。`summary` 是全时段误差和筛查统计，`days` 里有每天的读数、预测、阈值、质量标记和小时对比。
- 页面「导出逐日数据」下载当前工厂的完整逐日记录。命令行回测可一次生成三家工厂的 `daily.csv`、按绝对偏差降序的 `alerts.csv` 和 `summary.csv`。每次运行选新目录。

```powershell
python -m tools.opsd_meter_replay --input examples/opsd/grid_import_utc.csv --output-dir tmp/opsd-01/replay
python -m tools.export_opsd_page --output-dir tmp/opsd-01/public
```

如需从分钟表重新汇总，请按[数据说明](../examples/opsd/README.md)准备原文件。以下验收命令需要项目的 `dev` 和 `ui` 依赖，浏览器验收另需 Chrome 或 Playwright Chromium。

```powershell
python -m pytest -q tests/test_opsd_meter_audit.py tests/test_opsd_meter_replay.py tests/test_opsd_workbench.py
python -m tools.verify_opsd_browser
```

## English

Select *Baseline* to reproduce these results. The default [weekly model selection and meter evidence](opsd-models.md#english) has its own forecast errors and flags.

[Open Site 1 on July 21, 2016](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&mode=baseline&site=industrial1&date=2016-07-21) or use the [local English view](http://127.0.0.1:8020/decisions?source=opsd&lang=en&mode=baseline&site=industrial1&date=2016-07-21) after running the setup commands above. The local app supports [assignment and outcome reviews](opsd-actions.md#english) on meter plans. Public readings remain read-only. Task history stays on the local server.

The daily chart compares **2,125.844 kWh** of grid imports with a **359.000 kWh** forecast. Open *Forecast inputs* to see that two of the four Thursdays included estimates. The hourly chart compares actual imports with the previous Thursday, when the site imported **1,768.437 kWh**. The largest increase was **56.555 kWh from 18:00 to 19:00 UTC**. This is a week-over-week change. The forecast is daily.

Each Sunday, the median of the four preceding matching weekdays predicts each day of the coming week. Missing inputs leave gaps. The table above compares mean absolute error in kWh on the same days. The previous week was more accurate at Site 1. The median did better at Sites 2 and 3.

Of 1,636 meter-days, 1,629 passed validation, 1,545 had a forecast to score and 1,461 had enough history to screen. We flag absolute errors above the 95th percentile of the previous 56 calendar days, using at least 28 valid errors and excluding the day under review. Of the 107 flags, 68 were high and 39 were low. Three had a zero threshold. Check meter history and upstream estimates before drawing conclusions. Plant logs would be needed to confirm the cause.

Use *Export daily CSV* for the selected site's entire history. The replay command above produces three CSV files for all sites. The static export includes public data only. [Snapshot fields, attribution and rebuild steps](../examples/opsd/README.md).

**数据来源 / Source** · [Open Power System Data, Household Data, 2020-04-15](https://data.open-power-system-data.org/household_data/2020-04-15/) · [DOI](https://doi.org/10.25832/household_data/2020-04-15) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). EnergyTrace selected the industrial grid import meters, aggregated readings in UTC and calculated the forecasts and flags.

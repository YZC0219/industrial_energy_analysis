# 在工厂 3，先查哪三个小时？

[打开工作台](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-12-28) · [English](#english) · [购电表口径与原四周基准](opsd-meter-replay.md)

## 复查一次选模与归因

1. **先看预测是怎么来的。** 工厂 3 在 2016 年 12 月 28 日从电网买了 803.250 kWh。展开「查看依据」，上个周日是 12 月 25 日。此前 84 天中有 64 天可以公平比较。岭回归的平均绝对误差为 285.207 kWh，略低于四周加权的 286.238 kWh，所以这一周用岭回归。当天预测 2,318.060 kWh，比实际高了 1,514.810 kWh。
2. **再分开看预测和实际变化。** 上周三购电 2,469.250 kWh。当天比上周少买 1,666.000 kWh，上周读数比本次预测高 151.190 kWh。这两项相加，就是当天的预测偏差。证据面板保留正负号。
3. **把变化定位到小时。** 比较两个星期三的 24 个小时。07:00–10:00 UTC 的购电量从 511.250 降到 101.250 kWh。展开「分表核查记录」，通风表这三小时从 131.000 降到 25.250 kWh。逐小时变化分别为 −38.062、−36.938、−30.750 kWh。这三小时值得先查通风启停记录及当班安排。总表和分表的差值不能相加。
4. **试一个相反方向的例子。** [工厂 2 在 2017 年 2 月 7 日](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial2&date=2017-02-07)的 12:00–15:00 UTC 比上周少购电 19.645 kWh，光伏发电多了 7.384 kWh。要判断光伏实际抵消了多少购电，还需核对自用、上网和储能记录。

## 每周如何选模型

每家只用自己的电网购电总表。UTC 周日结束时，四种方法分别预测下周一至周日。目标日往前 7、14、21、28 天都是当时已知的日期。遇到缺测保留空值，真实零读数参与计算。

| 候选模型 | 如何计算 |
|---|---|
| 上周同期 | 读取 7 天前的购电量 |
| 四周中位数 | 四个相同星期几的购电量取中位数 |
| 四周加权 | 从近到远按 40%、30%、20%、10% 加权 |
| 岭回归 | 输入四个同期读数和星期几的独热编码。用截至周日的最近 364 天，至少 28 行有效训练样本。按本次训练集标准化，正则系数 10，截距不惩罚，负预测截到零 |

- **每周选择。** 取截至周日的前 84 个自然日（含周日），只比较四种模型当时已经发出的预测。当天及四个参考日都必须通过对账，且无来源插补。训练也遵守同样的读数条件。在共同日期上算平均绝对误差（MAE），越小越好。精确并列时依次优先四周中位数、上周同期、四周加权、岭回归。
- **样本不够时。** 共同可比日不足 28 天，暂用四周中位数。自动预测统一要求四个参考日齐全，缺一个就留空。预测发出后，即使周一、周二的实际读数已经出来，也不更改本周剩余日期的选择。
- **事后评价。** 只计入完成选模准备、四种预测与实际读数齐全、当天及四个参考日都无插补的日期。WAPE 为绝对误差总和除以实际购电总量。实际总量为零则留空。下表来自发布快照，数值按 kWh 显示三位小数。比较百分比用未舍入的误差计算。

| 工厂 / Site | 评分日 / Days | 四周中位数 / Median | 上周 / Last week | 加权 / Weighted | 岭回归 / Ridge | 按周选模 / Auto | 自动相对中位数 / Δ MAE |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 418 | 95.628 | 93.612 | 88.564 | 98.805 | 88.328 | −7.63% |
| 2 | 379 | 9.502 | 9.925 | 9.357 | 10.287 | 9.560 | +0.62% |
| 3 | 358 | 298.068 | 322.970 | 290.838 | 281.581 | 291.177 | −2.31% |

看到整段历史后，工厂 3 固定用岭回归的表现最好。当时能用的只有过去记录。回放里，岭回归在工厂 3 的 358 个可比日中入选了 201 天。工厂 2 的自动选模略差于固定四周中位数，保留这组结果方便后续比较。

## 哪些证据足够给出线索

「自动选模」和「四周基准」分别使用各自过去 56 个自然日的已知绝对误差，至少 28 个样本才算第 95 百分位。当日不参与当天阈值。绝对误差严格超过阈值才标记。筛查会保留准备期和涉及插补的可计算误差，选模与最终比较有更严格的样本要求。两种模式都能筛查 1,461 个表日，自动模式标出 98 个，四周基准标出 107 个。这两组日期有重叠。

| 自动模式的判断 | 表日 | 可以核对什么 |
|---|---:|---|
| 找到分表线索 | 47 | 查同一时段内的电网和辅助电表、运行记录 |
| 只能定位购电变化时段 | 30 | 分表没有足够对应变化，核对当班安排 |
| 参考读数涉及插补 | 14 | 先查计量记录，暂停设备判断 |
| 先核对预测参照 | 7 | 上周读数与预测的差距占主导，或实际周变化方向与预测偏差相反 |

总表变化按「当日 − 上周同期」计算，预测参照差为「上周同期 − 预测」。两项之和等于「当日 − 预测」。只在总表变化主导、方向相符、读数无插补且阈值非零时查分表。缺少任意一天的小时读数就停止这一步。

在同一 UTC 日内找与全天变化方向相同、变化量最大的连续 3 小时。只比较同厂、同日期、两天均通过对账且无插补的分表。用电设备和充电表按同方向查，光伏和放电表按反方向查。分表的全天变化和三小时合计都要符合预期。每小时两表方向吻合时取变化绝对值中较小的一个，其他小时记零。至少 2 小时吻合，且三项之和达到时段内总表同向变化量的 10%，才展示重合量最大的一块表。10% 是本项目的筛选规则。分表可能重叠，不能由此推算设备贡献率、故障或节能收益。

## 复现 / Reproduce

在装好项目依赖的仓库根目录执行。使用新的导出目录，避免覆盖已有实验。第一条命令读取主线自带的小时数据。最后一条命令启动本地工作台。

```powershell
python -m tools.opsd_model_backtest --output-dir tmp/opsd-models-01
python -m pytest -q tests/test_opsd_model_selection.py tests/test_opsd_attribution.py tests/test_opsd_workbench.py
python -m tools.verify_opsd_browser
python -m apps.platform --demo
```

[本地示例](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-12-28) · [示例 API](http://127.0.0.1:8020/api/v2/decisions/opsd/industrial3) · [原始数据复算](../examples/opsd/README.md)

| 输出 / File | 行数 / Rows | 内容 / Contents |
|---|---:|---|
| `scores.csv` | 15 | 各厂四个固定模型和自动策略的误差 / Scores for four models and the weekly policy |
| `issues.csv` | 236 | 每周选了谁、当时各自的误差 / Sunday decisions, sample sizes and prior scores |
| `predictions.csv` | 1,636 | 每天的预测、实际值、评分标记和自动阈值 / Daily forecasts, readings, eligibility and limits |
| `flags.csv` | 205 | 两种模式分行保留，按 `mode` 区分 / One row per flag per policy. Use `mode` to separate the two sets |

接口 `GET /api/v2/decisions/opsd/{site}` 保留原来的 `summary` 和逐日四周预测字段。新增 `backtest.issues`、`backtest.summary`、`days[].auto` 和两种模式各自的 `attribution`。网页下载使用当前选择的模式。分表文件缺失或校验失败时，总表预测仍可查看，暂停分表判断。公开发布要求两份数据完整。

## English

[Inspect Site 3 on December 28, 2016](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial3&date=2016-12-28). Under *How it works*, compare the 64 earlier days available on December 25. Ridge had the lowest MAE. It forecast 2,318.060 kWh and the meter recorded 803.250 kWh. From 07:00 to 10:00 UTC, the site imported 410.000 kWh less than the previous Wednesday. Ventilation consumption dropped by 105.750 kWh over the same hours. Check the shift schedule and ventilation logs. [Site 2](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial2&date=2017-02-07) illustrates the inverse pattern for solar generation.

Every Sunday each site forecasts the next Monday through Sunday. Four models compete on the same recorded dates in the previous 84 days. They use the previous matching weekday, the four-week median, a weighted mean (40/30/20/10% from newest to oldest), or ridge regression. Ridge uses the four lags and weekday indicators, standardizes on its own training fold and fits up to 364 days with at least 28 rows, penalty 10 and a nonnegative output. The target and reference readings used in training and evaluation must be valid and free of estimates. The lowest prior MAE wins. A tie favors median, last week, weighted mean and then ridge. Until 28 common validation days exist, the four-week median is used. Missing lags leave a gap in the automatic forecast.

The table above compares **1,155** eligible days after warm-up across the sites. It excludes estimates, missing readings and unavailable forecasts. The automatic policy reduced MAE at Sites 1 and 3. Site 2's MAE rose 0.62%. Full-record rankings are retrospective. They never influence earlier decisions.

Each policy screens errors against its own 95th percentile from the prior 56 calendar days, with at least 28 errors. Screening includes computable warm-up and estimated days. There are 98 automatic flags and 107 baseline flags. Keep the two sets separate. The automatic policy yielded 47 meter leads, 30 time windows without a matching channel, 14 cases involving estimates and 7 reference gaps.

For each eligible flag, separate the change since last week from the difference between last week and the forecast. If the measured change dominates, find its strongest three-hour window. Ignore incomplete or estimated meter pairs. A matching channel must agree with the daily and window direction, reversing the expected sign for generation and discharge. In each aligned hour, take the smaller absolute change of the two meters. Require at least two aligned hours and total overlap of at least 10% of the grid movement in that direction. Show only the strongest lead. The overlap is a ranking rule. It cannot establish a cause or quantify savings.

Run the commands above in a source checkout with project dependencies. Browser checks also need Playwright and a browser. The existing API keeps the four-week fields. Inspect `backtest.issues` for the decision on each Sunday, `days[].auto` for the selected forecast, and `attribution` for each policy's evidence. [Local English view](http://127.0.0.1:8020/decisions?source=opsd&lang=en&site=industrial3&date=2016-12-28).

[Open Power System Data, Household Data, 2020-04-15](https://data.open-power-system-data.org/household_data/2020-04-15/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · EnergyTrace aggregated public meter readings in UTC and derived the comparisons described here.

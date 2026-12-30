# 跨工厂节能投资组合怎么选？

[English](#english) · [单厂方案优先级](opsd-priorities.md) · [任务与核验](opsd-actions.md) · [多日校正和跨厂汇总](opsd-periods.md)

只有一名工程人员，两家工厂都想做移峰改造。能不能两家都做，取决于是否允许接续施工，以及有多少天可用。下面用同一批候选方案比较两种排期。

## 在工作台试一遍

运行 `python -m apps.platform --demo`，打开[本地工作台的德国三厂样例](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift)，从「整改台账」进入「跨厂投资组合优化」。审批和下发使用本地数据库，公开静态页只供回放。

选「德国三厂 · OPSD」，保留 15 元预算、12 次试算、14 天窗口、最多回本 6 次、单项及组合风险上限各 24 小时。先把每日可用人数改为 1，分别选择「同时开工」和「错峰开工」求解。手机上可展开「调整条件」。

| 人员与时间 | 入选方案 | 一次投入 | 预计净收益 |
| --- | --- | ---: | ---: |
| 2 人同时开工，14 天 | 工厂 1 和 3 都在第 1–7 天做 | 12.00 元 | 37.80 元 |
| 1 人同时开工，14 天 | 工厂 3，第 1–7 天 | 6.00 元 | 27.36 元 |
| 1 人错峰开工，14 天 | 工厂 1 第 1–7 天，工厂 3 第 8–14 天 | 12.00 元 | 37.80 元 |
| 1 人错峰开工，13 天 | 工厂 3，第 1–7 天 | 6.00 元 | 27.36 元 |

两个入选项目都是「10% 留余量移峰」。按 2016-11-29 的冻结预测，工厂 1 预计贡献 10.44 元、工厂 3 贡献 27.36 元。两项合计复核风险为 11 小时。若把风险折减设为 0.25 元/时，求解器用于比较的金额是 37.80 − 11 × 0.25 = **35.05 元**。把预算降到 8 元，只够选工厂 3。工厂 2 的纯移峰收益低于示例执行成本，停机方案还需确认。

用电历史来自德国工业电表，电价取奥地利日前参考价，投入、人力和天数为示例假设。排期从相对实施日第 1 天起算，和预测日期、演练基准日、核验窗口分开。这里的收益都属于预计值。

三块电表的记录起止日不同。将预测日期改为 2017-08-02，保留其余默认值，只有工厂 1 能参与计算，预计净收益 8.04 元。界面会列出未纳入的工厂和原因，接口的 `site_errors` 会记录工厂 2、3 当天没有数据。所有工厂都没有当天记录时，接口返回 `404 unknown_date`。日期在记录期内但没有可用预测时，返回 `409 no_portfolio_candidates`。

## 10 万元多厂预算演练

切换到「自定义多厂项目」，内置 8 项候选。按 10 万元预算、45 天窗口、单项风险上限 24 小时、组合上限 45 小时，60 天的保温升级超期，32 小时的停机项目超限且未确认。8 人同时开工时选入下表四项。人员收紧到 5 人，同时开工的预计净收益降至 114,000 元。改成错峰开工，可在 43 天内完成同样四项。

| 工厂与项目 | 实施日 | 用人 | 一次投入 | 预计净收益 |
| --- | --- | ---: | ---: | ---: |
| 一厂余热回用 | 1–40 | 3 | 45,000 | 61,000 |
| 二厂冷机优化 | 1–18 | 2 | 22,000 | 36,000 |
| 三厂循环水泵 | 19–33 | 2 | 18,000 | 31,000 |
| 二厂留余量移峰 | 34–43 | 1 | 12,000 | 26,500 |

合计投入 **97,000 元**，预计净收益 **154,500 元**，总用工 196 人天。表内的 8 人次分布在不同日期，单日峰值为 5 人。工作台可展开「按时段核对人数」查看哪些项目在同一天占用人手。

可下载空白或示例 CSV，编辑后一次导入 1–100 个项目。每行使用唯一 `id`。同一个 `group` 最多选一项，未填分组时按 `site` 分组。同厂可以给独立项目填写不同分组。金额最多两位小数，`net_yuan` 应填写同一评估周期内扣除成本后的净收益。系统不会再扣一次投入。确认企业现场的工种、人员日历、转场时间和停机条件后再排班。

## 如何判断最优和可执行

- `schedule_mode=parallel` 是默认值。所有项目第 1 天开工，用人量合计不能超过 `staff_limit`。`staggered` 允许跨厂接续施工，任何一天都不能突破这个上限。每项使用固定人数、连续施工，统一在 `max_lead_days` 内完成。工期为 0 但需要人手的项目占 1 天，无人且零工期的里程碑记第 0 天。人员按可互换计算，未建模技能、转场和休息日。
- `max_projects` 限制整个组合的入选总数。预算、同组互斥、回本次数、停机确认、单项与总复核风险都要满足。风险小时取自历史参考信号或自定义输入，不能解读为事故概率。
- 目标是最大化预计净收益减去 `risk_penalty_yuan × total_risk_hours`。非正收益项目不入选。以整数分逐级锁定最优值，再依次最小化总风险、一次投入和项目工期之和，完全同分时按项目 ID 升序优先。排期图给出一份可行排期，未单独优化最早完工日。
- [MILP 求解器](../intelligence/optimization/portfolio_milp.py)用 SciPy HiGHS 求组合，较大金额按万进制拆分，避免锁定金额时丢失分位。[人员排期](../intelligence/optimization/portfolio_schedule.py)尝试不同开工顺序，若证明无法排下，就排除包含该冲突的组合并重新求解。返回前再逐段核对实际占用。当前组合与预算试算共用 15 秒求解时限，无法证明最优时返回 `no_optimal_portfolio`，不开放该次结果的审批。
- 每次最多计算 7 个预算点，覆盖当前预算的 0%–150%，去掉重复金额并限制在 API 允许范围内。折线连接已求解的点。设置风险折减后，随预算增加而不会下降的是折减后的目标值，预计净收益可能下降。点击预算档位即可重新计算。
- `peak_staff` 和 `total_staff` 表示峰值人数，`staff_assignments` 是各项目用人之和。`staff_days` 表示总人天，`completion_days` 是本次排期的最后实施日，`total_lead_days` 是各项目原始工期之和。

## 审批与追踪

「方案 CSV」导出候选、落选原因、折减后金额和实施日。「审批快照 JSON」保留预测依据、试算次数、预算档位与排期。修改参数后先重算，提交时服务端复算并校验 `portfolio_token`。已有历史审批记录仍可读取。旧版未提交快照若指纹不匹配，需重新试算。

具备写权限时可提交、批准、退回或撤回立项。已批准的德国三厂组合可一次下发到各厂整改台账，任一站点失败整批回滚。下发后，执行追踪展示原计划、各厂任务和 1/7/14/28 天核验窗口。审批锁定预计、历史演练对比、现场核验实测分别汇总，演练差额不计入实测。自定义项目不能下发给真实电表。工作台不控制现场设备。

执行中遇到延期、缺员或核验收益偏低，可在审批卡片打开[执行偏差与重排](opsd-portfolio-replanning.md)。原审批和每次调整都可以回看。

## English

[Plan priorities](opsd-priorities.md#english) · [Task ledger](opsd-actions.md#english) · [Multi-day verification](opsd-periods.md#english)

Start `python -m apps.platform --demo`. Open the [local German meter example](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift&lang=en) and choose **Tasks → Portfolio optimizer**. The public replay has no access to the local ledger.

### Can one person cover two sites?

Keep the CNY 15 budget, 12 comparable runs, 14-day window and 24-hour risk caps. Set daily staff to one. Parallel starts select only Site 3 for a projected CNY 27.36 net. Staggered starts fit Site 1 on days 1–7 and Site 3 on days 8–14. The two buffered shifts cost CNY 12 upfront and project **CNY 37.80 net**. Shorten the window to 13 days or cut the budget to CNY 8 and only Site 3 remains. A risk charge of CNY 0.25/hour reduces the two-site objective by CNY 2.75 to **CNY 35.05**.

These estimates use frozen forecasts for German industrial meters on November 29, 2016, Austrian day-ahead reference prices and illustrative staffing, duration and cost assumptions. Risk hours are review signals. Implementation days are relative to the project start and independent of meter observation dates.

Meter histories cover different dates. On August 2, 2017, only Site 1 contributes to the default forecast, with CNY 8.04 projected net. The workbench lists the excluded sites and reasons from `site_errors`. The API returns `404 unknown_date` when every requested meter lacks that day and `409 no_portfolio_candidates` for an in-range date without a usable forecast.

**Custom projects** opens eight example proposals. At CNY 100,000 with five people over 45 days, parallel starts yield a projected CNY 114,000 net. Staggered starts fit four projects in 43 days with **CNY 97,000 upfront and CNY 154,500 projected net**. Three people work on waste heat recovery for days 1–40. Two cover chiller controls on days 1–18 and pump controls on days 19–33. One then works on buffered shifting on days 34–43. The plan uses 196 person-days with a peak of five.

### Selection and scheduling

- Default `parallel` starts all projects together. Set `schedule_mode` to `staggered` to share staff across sites. Each job uses a fixed crew on consecutive days. Zero-day work with a crew reserves one day. A zero-day milestone without staff uses day 0. Staff are interchangeable. Review skills, travel and days off separately.
- `staff_limit` caps daily occupancy. `max_lead_days` is the completion window. `max_projects` caps the total number selected. At most one project per `group` (default `site`) may be chosen. Budget, payback, shutdown confirmation and per-project and total risk limits also apply.
- The solver maximizes projected net less the hourly penalty times total risk hours. It locks each optimum in integer units, then minimizes risk, upfront cost and summed project durations, with ascending project IDs breaking any remaining tie. The schedule is a feasibility witness. Earliest completion is not an objective.
- The MILP uses integer-cent blocks for large amounts. A separate search checks all necessary start orders. Proven conflicts exclude infeasible sets and their supersets. The final schedule is checked again against daily capacity. The current result and its budget scenarios share a 15-second solve limit. An unproven optimum returns `no_optimal_portfolio`.
- `total_staff` and `peak_staff` report peak occupancy. `staff_assignments` sums project headcounts. `staff_days` sums person-days. `completion_days` is the last scheduled workday. The budget plot shows up to seven distinct solved points. With a penalty, the adjusted objective is nondecreasing with budget even when nominal net falls.

After approval, [review execution and reschedule pending projects](opsd-portfolio-replanning.md#english) when a site is delayed, a crew shrinks or observed savings fall short.

### API and verification

All paths below are relative to `/api/v2/decisions/opsd/portfolio`. Reading and optimizing require reader access. Proposal writes require writer access.

| Request | Purpose |
| --- | --- |
| `GET /optimize/defaults` | German meter policy, illustrative costs and enterprise example |
| `GET /template.csv` | Blank or `?sample=true` UTF-8 CSV |
| `POST /import-csv` | Validate 1–100 unique projects with cent precision and solve under the same scheduling policy |
| `POST /optimize` | Optimize `opsd` or `custom`, returning selections, relative days, occupancy intervals, exclusions, budget scenarios and a SHA-256 snapshot fingerprint |
| `GET /proposals` and `GET /proposals/{id}` | Inspect saved plans, including historical approvals |
| `POST /proposals` and `POST /proposals/{id}/events` | Recompute before submission, check the fingerprint and use revisions for approval, rejection or withdrawal |
| `POST /proposals/{id}/dispatch` | Create all site rehearsal tasks in one SQLite transaction for approved OPSD proposals. Custom projects return `409 custom_portfolio_not_dispatchable` |
| `GET /proposals/{id}/execution` | Track the locked schedule, task status and separate `expected`, `replay` and `verified_actual` results |

A minimal request to `POST /optimize` uses the built-in date and reference costs.

```json
{"source":"opsd","budget_yuan":15,"staff_limit":1,"max_lead_days":14,"schedule_mode":"staggered","risk_penalty_yuan":0.25}
```

The CSV export lists each candidate and its assigned days. The JSON snapshot includes the forecast basis and the inputs used for the fingerprint. Recalculate after editing. Replay differences never count as field savings. There is no device control.

```powershell
python -m pytest -q tests/test_portfolio_optimizer.py tests/test_portfolio_scheduling.py tests/test_opsd_portfolio_opt.py tests/test_portfolio_ledger.py tests/test_portfolio_dispatch.py tests/test_portfolio_robustness.py
python -m tools.verify_portfolio_runtime
python -m tools.verify_opsd_portfolio_opt_browser
```

# 施工延期后，剩下的项目怎么排？

[English](#english) · [投资组合与审批](opsd-portfolio-optimization.md) · [实测与工况校正](opsd-periods.md)

一厂临时停工，原来安排给它的人员能否先去三厂？打开一份带排期的已批准或已下发组合，就能在不改原审批的前提下，比较剩余工期内可以完成的项目。

## 在工作台试一遍

运行 `python -m apps.platform --demo --port 8021`，打开[德国三厂样例](http://127.0.0.1:8021/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift&lang=zh)。进入「整改台账 → 跨厂投资组合优化」，使用默认预算 15 元、2 人、14 天，提交立项并批准。展开「执行偏差与重排」。可先预览，再决定是否应用。相对工期从第 1 天开始，与历史电表日期、演练截止日分开。

在同一份原始计划上分别试算，先不要保存。默认两厂都在第 1–7 天施工，预测净收益合计 37.80 元。

| 现场变化 | 试算条件 | 新安排 | 待开工项目预计净收益 |
| --- | --- | --- | ---: |
| 一厂延后 | 一厂最早第 8 天开工 | 三厂第 1–7 天，一厂第 8–14 天 | 37.80 元 |
| 两厂都未开工且临时缺员 | 当前第 2 天，可用 1 人 | 三厂第 2–8 天，一厂暂缓 | 27.36 元 |
| 人员恢复 | 上一行基础上，第 3 天恢复满员 | 两项都排得下 | 37.80 元 |
| 三厂收益下调 | 当前第 1 天，2 人，填报三厂同周期净收益 12 元并注明来源 | 三厂按 12 元估算，一厂仍按 10.44 元 | 22.44 元 |

数字来自历史用电预测和示例投入。缺员一行少排一项，减少的 10.44 元是本期少覆盖的预计净收益。暂缓不会删除整改单，也不产生实际亏损记录。

## 怎么读偏差和新排期

- **时间与人数**。填入当前日、可用人数、各厂最早开工日。满员恢复日可留空，填写后从该日恢复原审批人数。将原排期剩余每天的用工与当日可用人数对比，查看首次缺员日、缺员天数和最大缺口。预计完工延误按在建项目剩余天数计算，包含今天。
- **在建与完工**。已开工的班组优先占用人员，核对其剩余工期。人员连在建项目都无法覆盖，或在建项目会超期时，页面展示冲突并阻止保存。已实施、已核验和已取消的任务不再参与求解。
- **待开工与暂缓**。只在原批准清单中选择，允许错峰开工。按整分计算预计净收益，扣除风险小时对应的折价，在原预算、风险和工期内最大化合计值。每项连续施工，用人固定。每天复核一次人员限制。无法确认最优解时停止试算。暂缓项目不计入新合计，恢复排期后才能开工。
- **保存与追溯**。只读账号可预览。写入账号填写调整人和原因后应用。版本记录保存当时的参数、收益依据、各厂安排及新旧合计。审批快照、原下发关联和任务编号不变。修改输入、他人推进任务或调整组合后，需要重新预览。下发前的调整随任务一并生效。自定义组合可重排，仍只支持演练。没有排期的旧审批可照常查看。

## 收益用哪一笔

调整前后都只统计同一批待开工项目。用工和完工日额外计入在建任务。只有同厂、同方案、已核验、可比、无质量问题且实测日已登记的现场记录可以选作参考。历史演练单不能充当实测依据。引用时需确认一个观测日可以代表一次执行。多日使用工况校正后的日均值，单日使用同价对比值。

例如，合成验收数据中七天校正收益 14.70 元，日均 2.10 元。按原方案 12 次执行、每次成本 0.50 元、一次投入 6 元计算，重新估算的净收益为 `(2.10 − 0.50) × 12 − 6 = 13.20` 元。若有可信的外部报表，可填入已扣除成本的同周期净收益及来源。两种估算都以审批净收益为上限，不会重复登记实测金额。默认德国三厂组合下发的是演练任务，现场参考来自单独核验的任务。平台不控制设备。

## English

Start `python -m apps.platform --demo --port 8021` and open the [German meter example](http://127.0.0.1:8021/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift&lang=en). Under **Tasks → Portfolio optimizer**, approve the default two-person, 14-day portfolio. Choose **Review & reschedule** on the approved or dispatched proposal. Day 1 is the original implementation start. It is independent of the meter archive and rehearsal dates.

| Change from the original schedule | Remaining work | Projected net |
| --- | --- | ---: |
| Site 1 ready on day 8 | Site 3 on days 1–7, Site 1 on days 8–14 | CNY 37.80 |
| Both pending on day 2 with one worker | Site 3 on days 2–8, Site 1 on hold | CNY 27.36 |
| Full crew back on day 3 | Both fit again | CNY 37.80 |
| Site 3 now projects CNY 12 net with both workers available | Site 1 keeps its CNY 10.44 estimate | CNY 22.44 |

The preview shows late starts, expected overruns and daily gaps between originally booked crews and available people. Enter remaining days for ongoing work, including today. These crews stay reserved. A conflict with existing work blocks saving. Finished, reviewed and cancelled tasks stay untouched. Only pending projects from the original approval, including those on hold, compete for the remaining crew and time. The solver maximizes risk-adjusted projected net in cents with continuous work periods and checks daily staffing. It stops if optimality cannot be confirmed.

Net comparisons use pending work only. Peak crew and finish day include ongoing work. A separate verified, comparable field review for the same site and plan can inform a new estimate. Use it only if one observation day represents one run. For example, a synthetic adjusted CNY 14.70 over seven days gives CNY 2.10 per run. Twelve runs at CNY 0.50 each and CNY 6 upfront yield CNY 13.20 net. Reported net figures require a source and cover the same period after costs. Both estimates are capped at approval. Neither adds a measured claim. Default dispatch creates rehearsal tasks, and no device commands are sent.

Readers can preview. Writers record the reason for applying a schedule. The original approval, dispatch and task IDs remain intact. A held task must be scheduled again before it can start. Approved custom portfolios can be rescheduled for planning only. The public replay has no access to the local ledger.

## API

`/api/v2/decisions/opsd/portfolio/proposals/{proposal_id}`

| Method | Suffix | Access | 用途 / Purpose |
| --- | --- | --- | --- |
| GET | `/replan` | Reader | 进度、核验依据和历史版本 / Read progress, reference options and history |
| POST | `/replan/preview` | Reader | 只读试算 / Compare with the current schedule |
| POST | `/replan` | Writer | 保留审批，原子更新待开工任务 / Append a revision and update pending tasks atomically |

Start from the returned `revision` and `conditions`. This example assumes a newly approved proposal at revision 2.

```json
{
  "revision": 2,
  "conditions": {
    "as_of_day": 2,
    "staff_limit": 1,
    "restore_day": 3,
    "ready_days": {"industrial1": 8},
    "remaining_days": {},
    "references": {}
  }
}
```

`ready_days` uses site IDs. `remaining_days` must cover each ongoing project by project ID. Each entry in `references` uses a pending project ID and either `{"field_task_id":"<id>"}` or `{"reported_net_yuan":12,"source":"Site review 35"}`. Pass the identical preview inputs plus `preview_token`, `actor` and `note` to apply. A token-authenticated user is recorded under their authenticated identity. Reload and preview again after a revision or progress conflict (HTTP 409). The server recomputes the plan before acquiring the SQLite write lock and rechecks the execution state inside the transaction.

```powershell
python -m pytest -q tests/test_replan_calendar.py tests/test_portfolio_replan.py tests/test_portfolio_dispatch.py
python -m tools.verify_portfolio_replan_browser
```

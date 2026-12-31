<p align="center"><img src="docs/assets/energytrace-banner.svg" width="100%" alt="EnergyTrace — Industrial energy decision support. Energy use in workshop W05 rose 29.44% in November." /></p>

<p align="center">
  <a href="https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en"><strong>Real sites ↗</strong></a> ·
  <a href="https://yzc0219.github.io/industrial_energy_analysis/">Demo report ↗</a> ·
  <a href="#try-the-workbench">Local setup</a> ·
  <a href="README.md"><strong>中文版</strong></a>
</p>

**EnergyTrace** is an industrial energy decision support platform. When a plant buys less power than expected, which hours changed? Did equipment draw less power, or did solar generation increase? Compare the forecast with grid imports and individual meters. Try moving demand between hours on a real meter. In the local app, assign a plan, record the work and compare readings before and after the change.

## Explore a dataset

| Dataset | What to look for |
|---|---|
| [Simulated plant P01](https://yzc0219.github.io/industrial_energy_analysis/) | Separate output changes from energy intensity. Run a corrective action and its review locally. |
| [German industrial meters](https://yzc0219.github.io/industrial_energy_analysis/plants/OPSD_DE.html) · [Weekly selection](https://yzc0219.github.io/industrial_energy_analysis/plants/OPSD_DE-auto.html) | The four-week median flags 107 site-days. Weekly model selection flags 98 on the same data. Inspect [hourly meter evidence in English](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en). |
| [Korean steel mill](https://yzc0219.github.io/industrial_energy_analysis/plants/REAL_STEEL_KR.html) | Compare electricity use, peak load and weather across 96 readings per day. |
| [Irish manufacturing plant](https://yzc0219.github.io/industrial_energy_analysis/plants/REAL_FACTORY_25.html) | Use four workshop groups and 43 meters to distinguish zero demand from missing readings. |
| [European steam study](https://yzc0219.github.io/industrial_energy_analysis/plants/REAL_HYBRID_24.html) | Estimate electric boiler costs from the study's hourly steam demand and electricity prices. The demand series is a model input. |

Switch datasets at the top right of any report. These reports are in Chinese. Costs use reference prices. [Sources, sampling rules and reproduction steps](data/real_diagnostics/README.md)

## How much can timing alone save?

[Try Site 3 on November 29, 2016](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial3&date=2016-11-29&mode=auto&view=shift). The weekly model forecast 1,997.722 kWh. Allowing 10% flexibility within each six-hour window moves **75.377 kWh** and cuts the estimated bill from **CNY 2,228.03 to CNY 2,222.20**. The CNY 5.83 difference comes from timing. Daily energy stays constant.

Checking the plan against that day's readings flags 21 hours. The [buffered plan](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial3&date=2016-11-29&mode=auto&view=shift&scenario=reserve) would save CNY 3.28 with 11 hours to review. This historical scenario pairs German meter data with Austrian day-ahead reference prices. The local app accepts your own 24 rates and a load that can be switched off. [Method and replay results](docs/opsd-shift.md#english)

## Which plan should come first?

[Compare five options for the same day](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&mode=auto&view=shift&priority=1&lang=en). Shifting 20% could cut the bill by **CNY 9.88** per run. Applying those changes to the previous four Tuesdays flags **63 of 96 hours** for review. A buffered 10% shift saves **CNY 3.28** per run and flags just **8 hours**.

Try an example with CNY 6 upfront, CNY 0.50 per run and 12 comparable runs. Allow up to 24 flagged hours and require payback within six runs. The **buffered 10% plan** comes first. It recovers the outlay on run three and projects **CNY 27.36 net** over all 12 runs. These are illustrative costs. [Enter your own costs and limits locally](docs/opsd-priorities.md#english).

**Can one crew cover two sites?** Open **Tasks → Portfolio optimizer** locally. On the November 29, 2016 German forecasts, a CNY 15 budget with one person over 14 days selects only Site 3 for parallel starts, projecting CNY 27.36 net. Staggered starts give each site seven days and raise projected net to **CNY 37.80**. Inspect daily staffing, cost, risk and exclusions, import your own projects or try the CNY 100,000 example. [See schedules, approvals and dispatch](docs/opsd-portfolio-optimization.md#english)

**What if a worker drops out after approval?** Approve both sites with two people. If neither site has started by day 2 and only one worker is available, only Site 3 fits in the remaining window, projecting CNY 27.36 net. A second worker returning on day 3 makes both feasible again. **Review & reschedule** also handles site delays and below-target field reviews. Every revision keeps the original approval. [Try the example](docs/opsd-portfolio-replanning.md#english)

## Did Site 3 actually save CNY 5.83?

On November 29, Site 3 bought **424 kWh more** than on the previous Tuesday. At the same hourly rates, that would cost **CNY 486.16 more**. The archive has no record of anyone implementing the plan. The comparison stays in the historical view and actual savings remain blank.

What changes when you look at a whole week? Open [Site 3 on March 12, 2016](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-03-12&view=shift&lang=en) and expand **Multi-day review**. The site imported **259.5 kWh less** than its weekday average over seven days. Accounting for machine activity and temperature gives a gap of **562.192437 kWh**. [See the calculation](docs/opsd-periods.md#english).

With field records, [assign a plan and record the work](docs/opsd-actions.md#english). Upload readings, output and temperature to separate rate, production and weather effects over **7, 14 or 28 days**. Open **Tasks → Savings across sites** for net confirmed results by observation date. Plan estimates stay separate. Historical rehearsals earn no credit.

## Imports fell 1,514.810 kWh short of the forecast. Where would you look first?

[Open Site 3 on December 28, 2016](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial3&date=2016-12-28). The previous Sunday, ridge regression had the lowest mean absolute error across **64 comparable days**. It predicted 2,318.060 kWh. The meter recorded 803.250 kWh.

The largest three-hour drop from the previous Wednesday was **07:00–10:00 UTC**. Grid imports fell from 511.250 to 101.250 kWh. Ventilation consumption fell from 131.000 to 25.250 kWh. Both meters were lower in all three hours. Check the ventilation schedule and shift logs first. The readings alone cannot establish a fault.

[![Site 3 forecast, grid imports and ventilation readings in EnergyTrace](docs/assets/energytrace-opsd-en.png)](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial3&date=2016-12-28)

## Does the same model work at every site?

Every Sunday the workbench uses the history available at that site to choose between last week's reading, a four-week median, a weighted mean and ridge regression. Each row compares daily mean absolute error (MAE) on identical dates in kWh. Lower is better.

| Site | Scored days | Fixed 4-week median | Weekly choice | Best fixed model in hindsight |
|---|---:|---:|---:|---|
| [Site 1](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial1) | 418 | 95.628 | 88.328 | Weighted mean |
| [Site 2](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial2&date=2017-02-07) | 379 | 9.502 | 9.560 | Weighted mean |
| [Site 3](https://yzc0219.github.io/industrial_energy_analysis/opsd/?lang=en&site=industrial3&date=2016-12-28) | 358 | 298.068 | 291.177 | Ridge |

Weekly selection reduced MAE by 7.63% at Site 1 and 2.31% at Site 3. At Site 2 it increased MAE by 0.62%. Open *How it works* to inspect the choice on any date. Switch to *Baseline* to review the original 107 flags.

The automatic policy flagged **98 meter-days**. Of these, 47 showed a matching change on another meter. Other flags point to a time window, estimated readings or a forecast reference that warrants a closer look.

Data from [Open Power System Data · Household Data 2020-04-15](https://data.open-power-system-data.org/household_data/2020-04-15/). [Backtest and evidence guide](docs/opsd-models.md#english) · [Original baseline](docs/opsd-meter-replay.md#english)

## Did output alone explain a 29.44% increase at the simulated factory?

In November 2025, the surface treatment shop (W05) used **41.92 more tonnes of coal equivalent (tce)** than in October. The shop had eight days without production in October and none in November. The surface area it treated rose from roughly 148,800 to 179,700 square metres.

At October's energy use per square metre, the extra work would have taken **29.51 tce**. The remaining **12.41 tce** came from using more energy per square metre. That's where I'd start looking for waste.

[![The workbench shows W05 going from 142.376 to 184.296 tce and separates the effects of output and energy per square metre.](docs/assets/energytrace-decisions.png)](docs/工业能源智能决策平台.md#energytrace-industrial-energy-decision-support)

Here are three things to try after opening this alert.

- **Forecast next week.** Check how far last week's forecast missed actual use, then look at the seven-day energy and cost estimates.
- **Move a shift.** Load the example hourly demand and tariffs. Moving production to cheaper hours cuts the projected daily bill from CNY 3,610 to CNY 2,750. The shop makes the same amount and uses the same electricity. The CNY 860 difference comes from timing. Switch to the **Equipment schedule** tab to test single-day MILP equipment constraints including minimum run rate (`min_rate`), minimum downtime (`min_down`) and maintenance windows (`maintenance_hours`).
- **Check the outcome.** Assign a task and record when the change took effect. The demo compares a 28-day baseline with 28 days after implementation, adjusting for output. It reports **−21.714601 tce** in savings. Energy use per square metre actually went up.

## Try the workbench

Use Python 3.12 or 3.13. The included snapshots let you run the demo without MySQL or downloading the raw datasets.

```bash
git clone --depth 1 https://github.com/YZC0219/industrial_energy_analysis.git energytrace-demo
cd energytrace-demo
python -m pip install -e ".[extensions]"
python -m apps.platform --demo --open
```

On Windows, you can also run [start_decisions.cmd](start_decisions.cmd) after installing dependencies. One process serves all three entry points.

- [Decision workspace](http://127.0.0.1:8020/decisions) for simulated actions and [custom pricing on the German meter replay](http://127.0.0.1:8020/decisions?source=opsd&lang=en&site=industrial3&date=2016-11-29&view=shift).
- [Plant workspace](http://127.0.0.1:8020/opsd/) for plant selection, anomaly evidence, reports and dashboards.
- [Application directory](http://127.0.0.1:8020/applications) for the pipeline monitor, data explorer, [v1 API](http://127.0.0.1:8020/docs) and [decision API](http://127.0.0.1:8020/decisions/docs).

If port `8020` is busy, add `--port 8021` and use that port in the links above.

For the [simulated factory](http://127.0.0.1:8020/decisions), choose **表面处理车间 · 2025-11**. The simulated factory interface is in Chinese. The [English walkthrough](docs/工业能源智能决策平台.md#energytrace-industrial-energy-decision-support) takes you from that alert to a completed review. The app saves tasks locally so you can pick up where you left off.

## Full-stack capabilities and container deployment

Alongside the single-process local workbench, the repository includes a modular full-stack web UI, authentication layer, uncertainty engine, enterprise telemetry/carbon closed-loop, and container deployment stack while keeping the existing `/decisions` UI and frozen 33-path v1 API intact:

- **React 19 + TypeScript 6-Tab Studio (`/studio`)**: Built under `apps/web/portfolio-studio/` with strictly in-memory access tokens across six integrated workspaces:
  1. **Cross-Plant Portfolio MILP**: interactive budget frontiers, bulk CSV import, SHA-256 proposal approval, and atomic dispatch;
  2. **Execution Replanning**: dynamic rescheduling and revision diffs on staffing, delay, or field-review changes;
  3. **Equipment MILP Scheduling**: 24-hour unit commitment with minimum run rate, minimum downtime, and maintenance windows;
  4. **Cross-Plant M&V Rollup**: site-level verification keeping locked estimates, replay comparisons, and verified field savings strictly separate;
  5. **Monte Carlo Uncertainty Stress-Test**: powered by `intelligence/optimization/portfolio_uncertainty.py` for deterministic seeded simulations (`P05`–`P95`, `CVaR90`, break-even tariff shock, variance attribution, and 2D tariff × forecast shock grid, tagged `is_simulation: true`);
  6. **Enterprise Data & Carbon/Shift Closed-Loop**: incremental telemetry ingestion with watermarks, quarantine, and 5-D quality scoring (`pipelines/ingestion/enterprise_ingest.py`), Scope 2 regional grid carbon accounting (`domain/carbon/emissions.py`, separating exact `0.0` location-based shift deltas from peak/valley marginal estimates), and 24h peak-shift simulation bridged directly into Portfolio MILP & Uncertainty stress tests. See [Enterprise telemetry, carbon & portfolio closed-loop](docs/enterprise-closed-loop.md#english).
- **Node.js + SSE + React Multi-Agent Workbench (`apps/agent-workbench/`)**: Standard `GET /api/events` Server-Sent Events streaming (32-client cap, heartbeat cleanup, multi-secret scrubbing, graceful shutdown) paired with a React 19 + TypeScript + Tailwind frontend and `/legacy` fallback.
- **HS256 JWT authentication & atomic refresh rotation (`ENERGY_AUTH_MODE=jwt`)**: Python stdlib HS256 signing and PBKDF2-SHA256 password hashes with HttpOnly `SameSite=Lax` refresh cookie atomic rotation (in-memory or Redis `SET NX EX`), plant-scoped RBAC isolation, and live permission reload, preserving existing `disabled` and `token` modes.
- **Production hardening & Docker Compose + Nginx stack (`infrastructure/docker/fullstack/`)**: Unauthenticated readiness probe `GET /api/v2/decisions/ops/health`, authenticated Prometheus `GET /api/v2/decisions/ops/metrics` (including `energytrace_enterprise_plants_total` and `energytrace_enterprise_telemetry_rows_total`), strict query-parameter bounds, and a non-root FastAPI + multi-stage Node-to-Nginx stack isolating MySQL, Redis, and FastAPI on an internal network while persisting both decision ledgers and `ENERGY_ENTERPRISE_DB` on the `decisions_data` volume.

Run `python -m tools.verify_fullstack_e2e --skip-npm` for a repeatable full-stack health check (Compose/CI YAML validation, Node workbench tests, and JWT, observability, portfolio dispatch/replan/uncertainty, and enterprise telemetry/carbon pytest suites). See the [Full-stack deployment guide](docs/fullstack-deployment.md#english) for build and container instructions.

## What’s in the simulated report?

The simulation covers **8 workshops, 6 energy sources and 731 days** in 2024–2025. The data generator uses seed `20240918`.

| Energy use | Energy cost | CO₂ emissions |
|---:|---:|---:|
| **63,759.63 tce** | **About CNY 215 million** | **156,783.46 tCO₂** |

Across four workshops, standby energy cost about **CNY 793,900** over 58 idle days. Applying 2024 energy use per unit to 2025 output gives estimated annual savings of **731 tce**, worth about **CNY 2.47 million** before project costs.

[Metric definitions](docs/指标字典.md) · [Interactive report](https://yzc0219.github.io/industrial_energy_analysis/)

## How the pieces fit together

I started with Python scripts to clean meter records, a MySQL star schema and 29 SQL analyses. The first report told me how much energy each workshop used and what it cost. I built the workbench to answer the next question. What should I check when a number looks wrong?

The [application](apps/) runs as one Python process. [Pipelines](pipelines/) prepare readings, [domain modules](domain/) handle meters and corrective actions, and [governance](governance/) keeps metric definitions consistent. [Forecasting, attribution and scheduling](intelligence/) and [database and deployment files](infrastructure/) live in separate folders. Legacy commands use these same implementations.

| Follow the data | Start here |
|---|---|
| From a raw reading to a reported figure | [Clean](pipelines/cleaning/clean_data.py) → [Load](pipelines/warehouse/import_mysql.py) → [Run SQL](infrastructure/mysql) → [Check definitions](governance/) |
| From a date range and workshop to a report | [Analysis context](domain/energy/analysis_context.py) → [Read, assemble and render](apps/report) |
| From public meter readings to a flagged day | [Audit readings](tools/opsd_meter_audit.py) → [Backtest](domain/energy/meter_forecast.py) → [Check other meters](domain/energy/meter_attribution.py) → [Inspect hourly changes](apps/web/decision_ui/electricity.js) |
| How plans are ranked | [Generate alternatives](apps/opsd_priorities.py) → [Check historical constraints, net savings and payback](intelligence/optimization/plan_priority.py) → [Audit the results](tools/audit_opsd_priorities.py) |
| Projected and observed savings | [Meter tasks](apps/opsd_tasks.py) → [One-day](domain/energy/grid_review.py) / [Multi-day](domain/energy/grid_window.py) → [Site totals](apps/opsd_portfolio.py) |
| From enterprise meters to Scope 2 carbon, shift & stress-testing | [Ingest & 5-D quality](pipelines/ingestion/enterprise_ingest.py) → [Scope 2 carbon](domain/carbon/emissions.py) → [24h analytics & bridge](apps/enterprise_analytics.py) → [Uncertainty engine](intelligence/optimization/portfolio_uncertainty.py) |
| From an alert to a follow-up | [Application](apps/platform.py) → [Energy analysis](domain/energy/decision_analysis.py) → [Tasks and reviews](domain/energy/remediation.py) |

The original `python src/make_report.py` and `src.api:app` entry points still work. Add functionality under [apps/report](apps/report/) or [API routes](apps/api/routers/).

## A separate experiment with 1.057 GB of public data

This broader benchmark includes more points than the three grid meters and 24 auxiliary meters in the workbench. I used public meter readings and grid data from Open Power System Data (OPSD) to test the cleaning and aggregation pipeline on one machine. PySpark 3.5.1 in `local[8]` mode took **56.78 seconds**, averaging **19.05 MB/s**.

The minute-level meter file went from **850.7 MB** of CSV to **100.89 MB** of Parquet, an **8.43×** compression ratio. The 24 meters yielded 55,371,192 observations, including 35,504,339 nulls. The job flagged 3 readings as `EXTREME_SPIKE` and found 35 daily outliers using the 2σ rule.

[Reproduce the benchmark](experiments/bigdata_benchmark/README.md) · [Run log](experiments/bigdata_benchmark/output/bigdata_run_report.json) · [HTML report file](experiments/bigdata_benchmark/output/bigdata_report.html)

## Two bugs I learned from

**Why did cleaning create more alerts?** I had dropped a whole row when one reading looked wrong. That left 34 workshop-days missing an energy source. Replacing just the bad reading and filling it from the same workshop, energy source and month brought the count down to zero.

**Why did the report stay the same after a successful load?** The new rows reached the fact table, but the calendar table stopped too early. An `INNER JOIN` silently removed the new dates. Cleaning now extends the calendar and the loader checks its coverage.

[Debugging notes and regression tests](docs/问题发现与工程复盘.md)

## Build the report

Use the `main` branch, Python 3.12 and MySQL 8.0+. [Configure the connection](docs/项目完整说明.md) using `MYSQL_USER` and `MYSQL_PWD`. Start with an empty practice database. The first run below rebuilds tables. For later incremental loads, use `python -m pipelines.warehouse.import_mysql`.

```bash
python -m pip install -e ".[extensions]"
python -m pipelines.ingestion.generate_data
python -m pipelines.cleaning.clean_data
python -m pipelines.warehouse.import_mysql --init --full --run-analysis
python -m apps.report.cli
```

Open `output/report.html` in your browser.

<details>
<summary><strong>Run diagnostics and inspect the pipeline</strong></summary>

Once the analysis files exist, start the API.

```bash
python -m uvicorn src.api:app --host 127.0.0.1 --port 8010
```

- [Diagnostics](http://127.0.0.1:8010/diagnostics) lets you filter alerts, inspect evidence and record a response. [Setup](docs/智能诊断工作台.md)
- [Pipeline status](http://127.0.0.1:8010/pipeline) shows the last run, reconciliation results and report timestamps. Run `python -m tools.collect_pipeline_status --interval 60` alongside the API to refresh the data every minute. [Details](docs/数据管道运行看板.md)

</details>

<details>
<summary><strong>Airflow and regression tests</strong></summary>

Run `docker compose -f infrastructure/docker/docker-compose.yml up -d --build` and trigger `energy_pipeline` in [Airflow](http://localhost:8080). See the [Windows guide](docs/Windows_Docker_故障排查与答辩演示.md).

```bash
python -m pytest -q
# With a MySQL test instance running
python -m pytest -m db -q
# After generating the report
node tools/verify_filter.mjs
```

The default test suite skips MySQL tests. The project keeps snapshots of 29 queries for comparison. [Testing guide](docs/测试文档.md)

</details>

## More to explore

The following guides are in Chinese.

- [System design](docs/系统设计文档.md) · [SQL cleaning across engines](infrastructure/mysql/declarative/README.md) · [Warehouse layers](docs/阶段一_分层数仓与分布式计算.md)
- [Forecasting](docs/阶段二_预测与智能归因.md) · [Real-time data](docs/阶段三_数据质量与实时管道.md) · [Recovery and retries](docs/告警与整体验收复验_20261004.md)
- [Reports and APIs](docs/语义层消费迁移_报告与API.md) · [Metabase](docs/Metabase语义层迁移.md) · [Delivery](docs/阶段四_服务化与可视化交付.md)
- [Energy baselines](docs/阶段五_能效基线与节能情景.md) · [Scheduling](docs/工业数据生命周期_四方向扩展.md) · [Experiments and next steps](docs/项目交付与剩余事项.md)
- [Full-stack deployment](docs/fullstack-deployment.md#english) · [Portfolio optimization](docs/opsd-portfolio-optimization.md#english) · [Full-stack verifier](tools/verify_fullstack_e2e.py)

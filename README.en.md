<p align="center"><img src="docs/assets/energytrace-banner.svg" width="100%" alt="EnergyTrace — Industrial energy decision support. Energy use in workshop W05 rose 29.44% in November." /></p>

<p align="center">
  <a href="https://yzc0219.github.io/industrial_energy_analysis/"><strong>Live report ↗</strong></a> ·
  <a href="#try-the-workbench">Local demo</a> ·
  <a href="#build-the-report">Setup</a> ·
  <a href="README.md"><strong>中文版</strong></a>
</p>

**EnergyTrace** helps you read a factory's energy bill. Explore two years of simulated data in the [online report](https://yzc0219.github.io/industrial_energy_analysis/), or run the decision workbench locally to investigate an alert, compare costs and follow up on a change.

## Energy use rose 29.44%. Did output alone explain it?

In November 2025, the surface treatment shop (W05) used **41.92 more tonnes of coal equivalent (tce)** than in October. The shop had eight days without production in October and none in November. The surface area it treated rose from roughly 148,800 to 179,700 square metres.

At October's energy use per square metre, the extra work would have taken **29.51 tce**. The remaining **12.41 tce** came from using more energy per square metre. That's where I'd start looking for waste.

[![The workbench shows W05 going from 142.376 to 184.296 tce and separates the effects of output and energy per square metre.](docs/assets/energytrace-decisions.png)](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/docs/工业能源智能决策平台.md#energytrace-industrial-energy-decision-support)

Here are three things to try after opening this alert.

- **Forecast next week.** Check how far last week's forecast missed actual use, then look at the seven-day energy and cost estimates.
- **Move a shift.** Load the example hourly demand and tariffs. Moving production to cheaper hours cuts the projected daily bill from CNY 3,610 to CNY 2,750. The shop makes the same amount and uses the same electricity. The CNY 860 difference comes from timing.
- **Check the outcome.** Assign a task and record when the change took effect. The demo compares a 28-day baseline with 28 days after implementation, adjusting for output. It reports **−21.714601 tce** in savings. Energy use per square metre actually went up.

## Try the workbench

The workbench is on the [development branch in PR #1](https://github.com/YZC0219/industrial_energy_analysis/pull/1). Use Python 3.12 or 3.13. The demo includes a snapshot of the simulated factory.

```bash
git clone --branch feat/energytrace-decision-workbench --single-branch https://github.com/YZC0219/industrial_energy_analysis.git energytrace-demo
cd energytrace-demo
python -m pip install -e ".[extensions]"
python -m apps.platform --demo
```

Open the [local workbench](http://127.0.0.1:8020/decisions) and choose **表面处理车间 · 2025-11**. The interface is in Chinese. The [English walkthrough](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/docs/工业能源智能决策平台.md#energytrace-industrial-energy-decision-support) takes you from that alert to a completed review. The app saves tasks locally so you can pick up where you left off.

## What's in the online report?

The simulation covers **8 workshops, 6 energy sources and 731 days** in 2024–2025. The data generator uses seed `20240918`.

| Energy use | Energy cost | CO₂ emissions |
|---:|---:|---:|
| **63,759.63 tce** | **About CNY 215 million** | **156,783.46 tCO₂** |

Across four workshops, standby energy cost about **CNY 793,900** over 58 idle days. Applying 2024 energy use per unit to 2025 output gives estimated annual savings of **731 tce**, worth about **CNY 2.47 million** before project costs.

[Metric definitions](docs/指标字典.md) · [Interactive report](https://yzc0219.github.io/industrial_energy_analysis/)

## How the pieces fit together

I started with Python scripts to clean meter records, a MySQL star schema and 29 SQL analyses. The first report told me how much energy each workshop used and what it cost. I built the workbench to answer the next question. What should I check when a number looks wrong?

| Follow the data | Start here |
|---|---|
| From a raw reading to a reported figure | [Clean](src/clean_data.py) → [Load](src/import_mysql.py) → [Run SQL](sql/) → [Check definitions](governance/) |
| From a date range and workshop to a report | [Analysis context](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/domain/energy/analysis_context.py) → [Read, assemble and render](https://github.com/YZC0219/industrial_energy_analysis/tree/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/apps/report) |
| From an alert to a follow-up | [Application](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/apps/platform.py) → [Energy analysis](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/domain/energy/decision_analysis.py) → [Tasks and reviews](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/domain/energy/remediation.py) |

The last two rows point to the workbench branch. The report and API still run through `src/make_report.py` and `src.api:app`.

## A separate experiment with 1.057 GB of public data

I used public meter readings and grid data from Open Power System Data (OPSD) to test the cleaning and aggregation pipeline on one machine. PySpark 3.5.1 in `local[8]` mode took **56.78 seconds**, averaging **19.05 MB/s**.

The minute-level meter file went from **850.7 MB** of CSV to **100.89 MB** of Parquet, an **8.43×** compression ratio. The 24 meters yielded 55,371,192 observations, including 35,504,339 nulls. The job flagged 3 readings as `EXTREME_SPIKE` and found 35 daily outliers using the 2σ rule.

[Reproduce the benchmark](bigdata_benchmark/README.md) · [Run log](bigdata_benchmark/output/bigdata_run_report.json) · [HTML report file](bigdata_benchmark/output/bigdata_report.html)

## Two bugs I learned from

**Why did cleaning create more alerts?** I had dropped a whole row when one reading looked wrong. That left 34 workshop-days missing an energy source. Replacing just the bad reading and filling it from the same workshop, energy source and month brought the count down to zero.

**Why did the report stay the same after a successful load?** The new rows reached the fact table, but the calendar table stopped too early. An `INNER JOIN` silently removed the new dates. Cleaning now extends the calendar and the loader checks its coverage.

[Debugging notes and regression tests](docs/问题发现与工程复盘.md)

## Build the report

Use the `main` branch, Python 3.12 and MySQL 8.0+. [Configure the connection](docs/项目完整说明.md) using `MYSQL_USER` and `MYSQL_PWD`. Start with an empty practice database. The first run below rebuilds tables. For later incremental loads, use `python src/import_mysql.py`.

```bash
python -m pip install -r requirements.txt -r requirements-extensions.txt
python src/generate_data.py
python src/clean_data.py
python src/import_mysql.py --init --full --run-analysis
python src/make_report.py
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

Run `docker compose up -d --build` and trigger `energy_pipeline` in [Airflow](http://localhost:8080). See the [Windows guide](docs/Windows_Docker_故障排查与答辩演示.md).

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

- [System design](docs/系统设计文档.md) · [SQL cleaning across engines](sql/declarative/README.md) · [Warehouse layers](docs/阶段一_分层数仓与分布式计算.md)
- [Forecasting](docs/阶段二_预测与智能归因.md) · [Real-time data](docs/阶段三_数据质量与实时管道.md) · [Recovery and retries](docs/告警与整体验收复验_20261004.md)
- [Reports and APIs](docs/语义层消费迁移_报告与API.md) · [Metabase](docs/Metabase语义层迁移.md) · [Delivery](docs/阶段四_服务化与可视化交付.md)
- [Energy baselines](docs/阶段五_能效基线与节能情景.md) · [Scheduling](docs/工业数据生命周期_四方向扩展.md) · [Experiments and next steps](docs/项目交付与剩余事项.md)

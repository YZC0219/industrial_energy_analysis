# 多厂数据与复现 / Plant data and reproduction

在项目根目录运行 `python -m apps.platform --demo --open`，点击「多厂工作台」。仓库中的日表和[电表快照](../../examples/opsd/)足够浏览报告、核对异常和回放德国电表。只有从原始文件重新装库时才需要大文件。

Run `python -m apps.platform --demo --open` from the repository root and open the plant workspace. The included daily tables and [meter snapshots](../../examples/opsd/) support the reports, anomaly review and German meter replay. Rebuilding the warehouse uses the original downloads.

## 数据来自哪里 / Sources and scope

| 样本 / Dataset | 数据处理 / Processing |
|---|---|
| [德国 OPSD / German meters](https://doi.org/10.25832/household_data/2020-04-15) | 3 块购电总表和 24 个辅助测点。按 UTC 相邻午夜累计读数之差计量，用逐分钟增量核对。Three grid meters and 24 auxiliary channels. UTC day totals reconcile with minute increments. |
| [韩国光阳钢厂 / Gwangyang steel mill](https://doi.org/10.24432/C52G8C) | `02` 使用 2018 年 365 个完整日，每天 96 个采样点。Each day contains 96 quarter-hour readings. The public report uses the dataset's reported CO₂ and an illustrative CNY 0.65/kWh tariff. |
| [爱尔兰制造厂 / Irish manufacturing](https://doi.org/10.5281/zenodo.19180972) · [论文 / Paper](https://www.mdpi.com/2306-5729/11/5/101) | `03` 按车间汇总分表，`04` 列出 43 块表的年度统计。两个原文件名保留了旧的地域标记，厂址以论文为准。The workshop totals exclude the main meter and PV. The filenames retain a legacy UK label. Report estimates use CNY 1.15/kWh and the example's UK proxy factor of 0.2174 kg CO₂/kWh. |
| [欧洲蒸汽研究 / Steam study](https://doi.org/10.5281/zenodo.15462750) | `06` 是研究模型的输入。2024 年 1 月 1 日只有 13 小时，统计使用其余 365 天，包含 2 月 29 日。The series is a research input. Costs assume 700 kWh per tonne, the hourly German spot price plus grid tariff with a floor of EUR 0.01/kWh, and CNY 7.80/EUR. The report uses 0.26 tCO₂/t of steam. |

**德国电表。** 1,636 条厂房日记录中，7 条没有通过完整性校验。其余 1,629 条都参与用电统计，其中 1,273 条能匹配 `05` 的参考价，356 条仅计电量。费用按可用的[日前市场价格](https://data.open-power-system-data.org/time_series/)日均值加 0.10 欧元/kWh 估算，参考价下限为 0.02 欧元/kWh，按 7.80 元/欧元折算。在线报告按 0.5703 kg CO₂/kWh 估算碳排。预测和分表对照能帮助定位需要检查的时段，故障原因需要现场记录佐证。

**German meters.** Of 1,636 site-days, 1,629 pass quality checks. Reference prices cover 1,273. The other 356 still count towards grid imports. File `05` supplies price and weather context only. The reference price uses available day-ahead quotes averaged by UTC day, EUR 0.10/kWh in additional charges, a floor of EUR 0.02/kWh and CNY 7.80/EUR. The public report uses 0.5703 kg CO₂/kWh. Meter changes identify intervals worth investigating. Confirming a cause requires operating records.

**爱尔兰分表。** 1,451 条车间日记录中，有 68 条全天没有一个合格窗口。报告列明这些日期并使用其余 1,383 条，其中 28 条在表中显示零用电。只要有可用读数就按实汇总，部分覆盖的日期可能低估全天用电。年度排名仅供排查，不能用来推断某台设备当天的故障。

**Irish submeters.** Of 1,451 workshop-days, 68 have no usable intervals. The report lists those dates separately and uses 1,383 rows, including 28 that display zero. Partially observed days may understate consumption. The annual asset ranking gives context for investigation.

## 重建与核对 / Rebuild and check

先按[主文档](../../README.md)在空的练习库准备模拟数据。重建公开数据时，`ENERGY_REAL_ROOT` 指向含 `asset_energy/`、`uci_steel_energy/`、`hybrid_steam_electric_2024/` 和 `context/` 的目录。把 `ENERGY_OPSD_ROOT` 指向含 `household_data_1min_singleindex.csv` 与 `time_series_60min_singleindex.csv` 的目录。原始数据、反馈库和连接密钥留在本机。

Start with an empty practice database as described in the [main guide](../../README.en.md). Use the two environment variables above to locate the raw downloads. Set the MySQL connection variables for the practice database. The Irish Parquet reader needs an optional pandas engine such as PyArrow. These commands read local files and write to the selected database.

```bash
python -m pip install pyarrow
python -m tools.ingest_real_plants
```

- 德国样本在工作台用 `OPSD_DE`，原有仓库 API 沿用 `REAL_OPSD_DE`。数据库的电表明细保存全部有效日，费用台账仅收录有参考价的日期。The workspace uses `OPSD_DE`. The warehouse API uses `REAL_OPSD_DE`. All valid readings go to the meter table. The cost ledger requires a price.
- 蒸汽台账按吨保留三位小数，日表保留四位。在线报告使用各样本标出的参考排放因子，数据库按已配置的年度因子计算。Steam ledger quantities use three decimal places, compared with four in the snapshot. The warehouse uses its configured year-specific emissions factors.
- [复核爱尔兰车间采样](../../pipelines/ingestion/factory_windows.py)时，可运行下面的 PowerShell 命令生成新副本。程序先核对日期、车间和电量，再追加窗口数。This optional PowerShell check writes a new CSV only after reconciling dates, workshop keys and energy totals.

```powershell
$snapshot = (Get-Item -Path "data/real_diagnostics/03_*.csv").FullName
python -m pipelines.ingestion.factory_windows --real-root "$env:ENERGY_REAL_ROOT" --snapshot "$snapshot" --output "factory-coverage-check.csv"
```

## 已有数据库如何升级 / Updating an existing warehouse

使用 MySQL 时，先用 `python -m tools.migrate_db --check` 查看待应用的版本。已有 003 的库可用 `python -m tools.migrate_db --apply` 更新视图，再运行一次 `--check`。这一步保留事实表和导入水位。只看在线报告或使用本地演示时，无需升级数据库。

For MySQL, inspect pending versions with `python -m tools.migrate_db --check`. On a version 003 warehouse, run `python -m tools.migrate_db --apply` and check again. This updates the view and preserves facts and import watermarks. The hosted reports and local demo need no database upgrade.

[迁移 004](../../infrastructure/mysql/migrations/004_plant_energy_factors.sql) 按工厂、能源和日期选择折标煤系数、排放因子和参考价。以爱尔兰样本的 1,000 kWh 为例，按样本代理因子 0.2174 kgCO₂/kWh 计算，结果是 217.4 kgCO₂。韩国在线报告展示数据集报告值，数据库按年度因子估算，两者口径不同。

[Migration 004](../../infrastructure/mysql/migrations/004_plant_energy_factors.sql) selects the energy conversion factor, emissions factor and reference price by plant, energy type and date. For the Irish sample, 1,000 kWh at its proxy factor of 0.2174 kgCO₂/kWh yields 217.4 kgCO₂. The Korean web report uses dataset-reported emissions, while the warehouse estimates emissions using an annual factor.

[预测回测与归因 / Backtests and attribution](../../docs/opsd-models.md) · [日表边界测试 / Boundary tests](../../tests/test_industrial_meter_days.py) · [报告口径测试 / Report checks](../../tests/test_plant_integration.py)

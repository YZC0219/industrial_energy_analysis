# 三块工业购电表 / Industrial grid import meters

[打开工作台 / Explore the data](https://yzc0219.github.io/industrial_energy_analysis/opsd/) · [分析方法 / Methods](../../docs/opsd-meter-replay.md)

来源 / Source · Open Power System Data. 2020. [Data Package Household Data, version 2020-04-15](https://data.open-power-system-data.org/household_data/2020-04-15/). [DOI 10.25832/household_data/2020-04-15](https://doi.org/10.25832/household_data/2020-04-15). [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [下载记录 / Download record](../../bigdata_benchmark/data/provenance.json).

能迹从已发布的分钟累计读数中选取三块工业购电总表，按 UTC 汇总到小时和天。只统计从电网购入的电量。光伏自用、储能和设备分表不叠加。工作台直接读取 [grid_import_utc.csv](grid_import_utc.csv)，不需要原始大文件。

EnergyTrace selected three cumulative industrial grid import meters from the minute file and aggregated differences into UTC hours and days. This measures grid imports. On-site generation, storage and equipment submeters are excluded. The app reads the compact CSV directly.

| 字段 / Field | 说明 / Definition |
|---|---|
| `meter`, `date_utc` | 每块表每天一行。One row per UTC date and meter, from `DE_KN_industrial1_grid_import` through `DE_KN_industrial3_grid_import`. |
| `missing_intervals`, `counter_drops`, `spikes` | 缺读、倒退、突增的分钟区间数。Counts of intervals with missing endpoints, negative differences or increases above 50 kWh per minute. |
| `reconciled` | 上述计数均为零，且 24 小时之和等于午夜表差。All checks pass and the hourly sum matches the change between midnight readings. |
| `daily_kwh`, `h00_kwh` … `h23_kwh` | 日购电量与逐小时购电量。Daily and hourly energy in kWh. Excluded days have empty cells. Measured zeros stay zero. |
| `h00_estimated` … `h23_estimated` | 每小时涉及来源插补的分钟区间数。A minute interval counts once if either endpoint was marked as interpolated for that meter by OPSD. |

## 从原始读数重算 / Rebuild from source

只在重算时需要[原始分钟文件](https://data.open-power-system-data.org/household_data/2020-04-15/household_data_1min_singleindex.csv)。将它放到 `bigdata_benchmark/data/`，也可用 `--input` 指定其他位置。在仓库根目录运行，选择不存在的输出文件。

To rebuild, put the original `household_data_1min_singleindex.csv` in `bigdata_benchmark/data/` or supply its location with `--input`. Use a new output file. Run from the repository root.

```powershell
python -m tools.opsd_meter_audit --output tmp/opsd-01/meters.csv
Get-FileHash -Algorithm SHA256 tmp/opsd-01/meters.csv
```

- 原文件 / Source SHA-256 · `4f460aa6f43916d602672571926336b08ff6e48a92230bbd922999c844a74d2e`
- 小时汇总 / Derived CSV SHA-256 (UTF-8, LF) · `8d58ee7d95a8a74ef6cb33d6130f220557b7ffe57199727945f89304b1bb4156`

[工作台读取层](../../apps/opsd.py)会校验文件内容。文件缺失或校验失败时，公开数据页面会提示重试。If validation fails, the public view reports an error and offers a retry. Each local factory keeps its own data source.

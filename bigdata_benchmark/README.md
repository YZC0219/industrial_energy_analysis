# 1GB 真实能耗大数据压测子目录（bigdata_benchmark）

本目录独立存放 **1.057 GB** Open Power System Data（OPSD）真实工业/电网能耗数据的抓取、PySpark 清洗聚合压测脚本与产出报告，与主工程 `src/`、`data/`、`output/` 隔离，方便单独查看与复现。

## 目录结构

- `scripts/fetch_opsd_1gb.py`：合规抓取 OPSD 1 分钟工业电表 + 15/60 分钟电网负荷数据（含 `robots.txt` 检查与 SHA-256 溯源）
- `scripts/run_opsd_1gb_spark.py`：本机 PySpark 3.5.1（`local[8]`，8 GB 内存）全量 ODS → DWD（Parquet 分区）→ ADS（日/月聚合 + 2σ 异常检测）流水线
- `data/`：1.057 GB 原始 CSV 及 `provenance.json`（大体积 CSV 已 gitignore）
- `output/`：
  - `bigdata_report.html`：独立可视化压测报告
  - `bigdata_run_report.json`：详细耗时、吞吐与统计指标
  - `ads_facility_daily.csv` / `ads_grid_monthly_15min.csv` / `ads_grid_monthly_60min.csv`：聚合结果表
  - `dwd_1min_parquet/`：按 `year_month` 分区的 DWD Parquet 数仓文件（已 gitignore）

## 复现命令

```powershell
# 1. 下载/校验 1.057 GB 数据（已有文件会自动复用）
python bigdata_benchmark/scripts/fetch_opsd_1gb.py

# 2. 运行本机 PySpark 全量压测
python bigdata_benchmark/scripts/run_opsd_1gb_spark.py
```

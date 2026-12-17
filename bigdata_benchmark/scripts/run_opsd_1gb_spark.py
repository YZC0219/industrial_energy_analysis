# -*- coding: utf-8 -*-
"""Run a full local PySpark big-data ETL & analytics pipeline on the ~1.06 GB OPSD dataset.

Stages:
  1. ODS load & volume audit across 3 multi-resolution OPSD CSVs (~1.06 GB total)
  2. DWD cleaning, unpivot, quality checks & partitioned Parquet write
  3. ADS daily/monthly industrial & grid aggregations + 2-sigma anomaly detection
  4. Benchmark metrics & standalone HTML summary report under output/bigdata_opsd_1gb/
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Ensure Windows Hadoop winutils and Python executable are configured before Spark starts
os.environ.setdefault("HADOOP_HOME", r"D:\hadoop_win")
if r"D:\hadoop_win\bin" not in os.environ.get("PATH", ""):
    os.environ["PATH"] = r"D:\hadoop_win\bin;" + os.environ.get("PATH", "")
os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)

from pyspark.sql import SparkSession, Window
from pyspark.sql import functions as F
from pyspark.sql.types import DoubleType

BENCH_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BENCH_DIR / "data"
OUT_DIR = BENCH_DIR / "output"
SPARK_LOCAL_DIR = BENCH_DIR / "tmp" / "spark_local"


def dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def build_spark() -> SparkSession:
    SPARK_LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    return (
        SparkSession.builder.master("local[8]")
        .appName("EnergyTrace-OPSD-1GB-BigData-Pipeline")
        .config("spark.driver.memory", "8g")
        .config("spark.sql.shuffle.partitions", "16")
        .config("spark.sql.adaptive.enabled", "true")
        .config("spark.local.dir", str(SPARK_LOCAL_DIR))
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )


def run_household_1min(spark: SparkSession, csv_path: Path, out_dir: Path) -> dict:
    t0 = time.time()
    df = spark.read.option("header", True).csv(str(csv_path))
    all_cols = df.columns
    row_count = df.count()
    t_load = time.time() - t0

    # Pick real industrial + public + representative residential meter columns
    meter_cols = [
        c for c in all_cols
        if c.startswith("DE_KN_industrial")
        or c.startswith("DE_KN_public")
        or c.startswith("DE_KN_residential1_")
        or c.startswith("DE_KN_residential2_")
    ]
    # Limit to at most 24 meter columns to keep unpivoted fact table fast & crisp while scanning full 850MB CSV
    meter_cols = meter_cols[:24]

    t1 = time.time()
    # Cast selected columns and stack into long format (unpivot)
    stack_expr = ", ".join([f"'{c}', cast(`{c}` as double)" for c in meter_cols])
    long_df = (
        df.select(
            F.to_timestamp("utc_timestamp").alias("ts"),
            F.expr(f"stack({len(meter_cols)}, {stack_expr}) as (meter_id, cumulative_kwh)"),
        )
        .filter(F.col("ts").isNotNull())
        .withColumn("date", F.to_date("ts"))
        .withColumn("year_month", F.date_format("ts", "yyyy-MM"))
        .withColumn("facility", F.regexp_extract("meter_id", r"^(DE_KN_[a-z]+\d+)", 1))
    )

    # Data quality audit on unpivoted readings
    qa = long_df.agg(
        F.count("*").alias("total_cells"),
        F.sum(F.when(F.col("cumulative_kwh").isNull(), 1).otherwise(0)).alias("null_cells"),
        F.sum(F.when(F.col("cumulative_kwh") < 0, 1).otherwise(0)).alias("negative_cells"),
    ).collect()[0]

    # Compute 1-minute incremental kWh using window lag per meter
    valid_df = long_df.filter(F.col("cumulative_kwh").isNotNull() & (F.col("cumulative_kwh") >= 0))
    w = Window.partitionBy("meter_id").orderBy("ts")
    dwd_df = (
        valid_df.withColumn("prev_kwh", F.lag("cumulative_kwh").over(w))
        .withColumn("delta_kwh", F.col("cumulative_kwh") - F.col("prev_kwh"))
        .withColumn(
            "dq_flag",
            F.when(F.col("prev_kwh").isNull(), F.lit("FIRST_ROW"))
            .when(F.col("delta_kwh") < 0, F.lit("COUNTER_RESET"))
            .when(F.col("delta_kwh") > 50.0, F.lit("EXTREME_SPIKE"))
            .otherwise(F.lit("OK")),
        )
        .withColumn(
            "clean_delta_kwh",
            F.when(F.col("dq_flag") == "OK", F.col("delta_kwh")).otherwise(F.lit(None).cast(DoubleType())),
        )
    )

    # Write partitioned Parquet (DWD layer)
    parquet_dir = out_dir / "dwd_1min_parquet"
    if parquet_dir.exists():
        shutil.rmtree(parquet_dir, ignore_errors=True)
    dwd_df.select("ts", "date", "year_month", "facility", "meter_id", "clean_delta_kwh", "dq_flag").write.mode(
        "overwrite"
    ).partitionBy("year_month").parquet(str(parquet_dir))
    t_dwd = time.time() - t1

    # Read back Parquet for ADS daily aggregation & 2-sigma anomaly detection
    t2 = time.time()
    p_df = spark.read.parquet(str(parquet_dir))
    dq_breakdown = {
        r["dq_flag"]: r["cnt"]
        for r in p_df.groupBy("dq_flag").count().withColumnRenamed("count", "cnt").collect()
    }

    daily_df = (
        p_df.filter(F.col("dq_flag") == "OK")
        .groupBy("facility", "date")
        .agg(
            F.round(F.sum("clean_delta_kwh"), 3).alias("daily_kwh"),
            F.round(F.max("clean_delta_kwh"), 4).alias("peak_1min_kwh"),
            F.count("*").alias("valid_minutes"),
        )
    )
    fac_stats = daily_df.groupBy("facility").agg(
        F.avg("daily_kwh").alias("mean_kwh"),
        F.stddev("daily_kwh").alias("std_kwh"),
    )
    daily_scored = (
        daily_df.join(fac_stats, on="facility", how="left")
        .withColumn(
            "z_score",
            F.when(F.col("std_kwh") > 0, (F.col("daily_kwh") - F.col("mean_kwh")) / F.col("std_kwh")).otherwise(0.0),
        )
        .withColumn("is_anomaly_2sigma", F.abs(F.col("z_score")) >= 2.0)
    )

    facility_summary = (
        daily_scored.groupBy("facility")
        .agg(
            F.count("*").alias("active_days"),
            F.round(F.sum("daily_kwh"), 2).alias("total_kwh"),
            F.round(F.avg("daily_kwh"), 2).alias("avg_daily_kwh"),
            F.round(F.max("daily_kwh"), 2).alias("max_daily_kwh"),
            F.sum(F.when(F.col("is_anomaly_2sigma"), 1).otherwise(0)).alias("anomaly_days_2sigma"),
        )
        .orderBy(F.desc("total_kwh"))
        .collect()
    )

    # Export ADS daily CSV (via pandas/python to avoid Hadoop native csv-commit clutter)
    ads_rows = daily_scored.orderBy("facility", "date").collect()
    ads_csv = out_dir / "ads_facility_daily.csv"
    with open(ads_csv, "w", encoding="utf-8-sig", newline="") as f:
        f.write("facility,date,daily_kwh,peak_1min_kwh,valid_minutes,z_score,is_anomaly_2sigma\n")
        for r in ads_rows:
            f.write(
                f"{r['facility']},{r['date']},{r['daily_kwh']},{r['peak_1min_kwh']},"
                f"{r['valid_minutes']},{round(r['z_score'] or 0.0, 3)},{int(bool(r['is_anomaly_2sigma']))}\n"
            )
    t_ads = time.time() - t2

    csv_bytes = csv_path.stat().st_size
    pq_bytes = dir_size_bytes(parquet_dir)
    return {
        "file": csv_path.name,
        "csv_size_mb": round(csv_bytes / (1024 * 1024), 2),
        "raw_rows": row_count,
        "raw_columns": len(all_cols),
        "selected_meters": len(meter_cols),
        "unpivoted_cells": int(qa["total_cells"]),
        "null_cells": int(qa["null_cells"]),
        "negative_cells": int(qa["negative_cells"]),
        "dq_breakdown": dq_breakdown,
        "parquet_size_mb": round(pq_bytes / (1024 * 1024), 2),
        "compression_ratio": round(csv_bytes / max(pq_bytes, 1), 2),
        "load_seconds": round(t_load, 2),
        "dwd_parquet_seconds": round(t_dwd, 2),
        "ads_agg_seconds": round(t_ads, 2),
        "facility_summary": [r.asDict() for r in facility_summary],
    }


def run_grid_timeseries(spark: SparkSession, csv_path: Path, resolution: str, out_dir: Path) -> dict:
    t0 = time.time()
    df = spark.read.option("header", True).csv(str(csv_path))
    rows = df.count()
    cols = len(df.columns)

    # Identify Germany load, solar, wind columns if present
    load_col = "DE_load_actual_entsoe_transparency"
    solar_col = "DE_solar_generation_actual"
    wind_col = "DE_wind_generation_actual"
    present = [c for c in (load_col, solar_col, wind_col) if c in df.columns]

    sel = [F.to_timestamp("utc_timestamp").alias("ts")] + [
        F.col(c).cast("double").alias(c) for c in present
    ]
    clean = df.select(*sel).filter(F.col("ts").isNotNull()).withColumn("year_month", F.date_format("ts", "yyyy-MM"))

    monthly = (
        clean.groupBy("year_month")
        .agg(
            F.count("*").alias("records"),
            F.round(F.avg(load_col), 1).alias("avg_load_mw") if load_col in present else F.lit(None).alias("avg_load_mw"),
            F.round(F.max(load_col), 1).alias("peak_load_mw") if load_col in present else F.lit(None).alias("peak_load_mw"),
            F.round(F.avg(solar_col), 1).alias("avg_solar_mw") if solar_col in present else F.lit(None).alias("avg_solar_mw"),
            F.round(F.avg(wind_col), 1).alias("avg_wind_mw") if wind_col in present else F.lit(None).alias("avg_wind_mw"),
        )
        .filter(F.col("avg_load_mw").isNotNull())
        .orderBy("year_month")
        .collect()
    )

    out_csv = out_dir / f"ads_grid_monthly_{resolution}.csv"
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as f:
        f.write("year_month,records,avg_load_mw,peak_load_mw,avg_solar_mw,avg_wind_mw,renewable_share_pct\n")
        for r in monthly:
            load_v = r["avg_load_mw"] or 0.0
            ren = (r["avg_solar_mw"] or 0.0) + (r["avg_wind_mw"] or 0.0)
            share = round(ren * 100.0 / load_v, 2) if load_v > 0 else 0.0
            f.write(
                f"{r['year_month']},{r['records']},{r['avg_load_mw']},{r['peak_load_mw']},"
                f"{r['avg_solar_mw']},{r['avg_wind_mw']},{share}\n"
            )

    elapsed = time.time() - t0
    return {
        "file": csv_path.name,
        "resolution": resolution,
        "csv_size_mb": round(csv_path.stat().st_size / (1024 * 1024), 2),
        "raw_rows": rows,
        "raw_columns": cols,
        "months_with_de_load": len(monthly),
        "elapsed_seconds": round(elapsed, 2),
        "sample_latest_months": [r.asDict() for r in monthly[-6:]],
    }


def write_html_report(report: dict, html_path: Path) -> None:
    fac_rows = "".join(
        f"<tr><td>{f['facility']}</td><td>{f['active_days']}</td>"
        f"<td>{f['total_kwh']:,.2f}</td><td>{f['avg_daily_kwh']:,.2f}</td>"
        f"<td>{f['max_daily_kwh']:,.2f}</td><td>{f['anomaly_days_2sigma']}</td></tr>"
        for f in report["household_1min"]["facility_summary"]
    )
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>能迹 · 1GB 真实能耗数据 PySpark 压测与分析报告</title>
<style>
  body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; margin: 24px auto; max-width: 1080px; color: #1f2937; background: #f8fafc; }}
  h1, h2 {{ color: #0f172a; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin: 18px 0; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px 16px; box-shadow: 0 1px 2px rgba(0,0,0,.04); }}
  .card .label {{ font-size: 12px; color: #64748b; }}
  .card .val {{ font-size: 24px; font-weight: 700; color: #0284c7; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff; border-radius: 8px; overflow: hidden; margin-top: 12px; }}
  th, td {{ padding: 10px 12px; border-bottom: 1px solid #e2e8f0; text-align: right; font-size: 14px; }}
  th:first-child, td:first-child {{ text-align: left; }}
  th {{ background: #f1f5f9; color: #334155; }}
  .note {{ background: #ecfeff; border-left: 4px solid #06b6d4; padding: 12px 16px; border-radius: 6px; margin: 16px 0; }}
</style>
</head>
<body>
  <h1>能迹（EnergyTrace）· 1GB 真实能耗数据 PySpark 运行报告</h1>
  <div class="note">
    数据源：Open Power System Data (OPSD) 官方开放数据集（1 分钟级工业/公共/建筑智能电表 + 15/60 分钟级欧洲电网负荷与风光发电），总计 <b>{report['total_input_mb']} MB ({report['total_input_gb']} GB)</b>。<br/>
    运行环境：Windows 本地 PySpark {report['spark_version']}（<code>local[8]</code>，Driver 8 GB），总耗时 <b>{report['total_pipeline_seconds']} 秒</b>，综合吞吐 <b>{report['throughput_mb_per_sec']} MB/s</b>。
  </div>
  <div class="cards">
    <div class="card"><div class="label">原始真实数据量</div><div class="val">{report['total_input_gb']} GB</div></div>
    <div class="card"><div class="label">总耗时（读+洗+存+聚合）</div><div class="val">{report['total_pipeline_seconds']} s</div></div>
    <div class="card"><div class="label">处理吞吐量</div><div class="val">{report['throughput_mb_per_sec']} MB/s</div></div>
    <div class="card"><div class="label">1分钟级展平观测点</div><div class="val">{report['household_1min']['unpivoted_cells']:,}</div></div>
    <div class="card"><div class="label">Parquet 压缩比</div><div class="val">{report['household_1min']['compression_ratio']}×</div></div>
  </div>
  <h2>一、1 分钟级工业/公共/建筑设施能耗与 2σ 异常统计（850.7 MB CSV）</h2>
  <table>
    <thead><tr><th>设施编号</th><th>有效天数</th><th>累计用电 (kWh)</th><th>日均用电 (kWh)</th><th>峰值日用电 (kWh)</th><th>2σ 异常天数</th></tr></thead>
    <tbody>{fac_rows}</tbody>
  </table>
  <h2>二、各阶段实测耗时</h2>
  <table>
    <thead><tr><th>数据集</th><th>体积 (MB)</th><th>原始行数</th><th>列数</th><th>耗时 (s)</th></tr></thead>
    <tbody>
      <tr><td>{report['household_1min']['file']}</td><td>{report['household_1min']['csv_size_mb']}</td><td>{report['household_1min']['raw_rows']:,}</td><td>{report['household_1min']['raw_columns']}</td><td>{round(report['household_1min']['load_seconds'] + report['household_1min']['dwd_parquet_seconds'] + report['household_1min']['ads_agg_seconds'], 2)}</td></tr>
      <tr><td>{report['grid_60min']['file']}</td><td>{report['grid_60min']['csv_size_mb']}</td><td>{report['grid_60min']['raw_rows']:,}</td><td>{report['grid_60min']['raw_columns']}</td><td>{report['grid_60min']['elapsed_seconds']}</td></tr>
      <tr><td>{report['grid_15min']['file']}</td><td>{report['grid_15min']['csv_size_mb']}</td><td>{report['grid_15min']['raw_rows']:,}</td><td>{report['grid_15min']['raw_columns']}</td><td>{report['grid_15min']['elapsed_seconds']}</td></tr>
    </tbody>
  </table>
</body>
</html>
"""
    html_path.write_text(html, encoding="utf-8")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    f_1m = DATA_DIR / "household_data_1min_singleindex.csv"
    f_60m = DATA_DIR / "time_series_60min_singleindex.csv"
    f_15m = DATA_DIR / "time_series_15min_singleindex.csv"
    for p in (f_1m, f_60m, f_15m):
        if not p.exists():
            raise FileNotFoundError(f"Missing input file: {p}")

    total_t0 = time.time()
    spark = build_spark()
    spark.sparkContext.setLogLevel("ERROR")
    try:
        print("[1/3] Running PySpark pipeline on household_data_1min_singleindex.csv (850.7 MB)...", flush=True)
        res_1m = run_household_1min(spark, f_1m, OUT_DIR)
        print(
            f"  Done 1min: rows={res_1m['raw_rows']:,}, unpivoted={res_1m['unpivoted_cells']:,}, "
            f"parquet={res_1m['parquet_size_mb']} MB ({res_1m['compression_ratio']}x), "
            f"time={res_1m['load_seconds']}+{res_1m['dwd_parquet_seconds']}+{res_1m['ads_agg_seconds']}s",
            flush=True,
        )

        print("[2/3] Running PySpark pipeline on time_series_60min_singleindex.csv (124.3 MB)...", flush=True)
        res_60m = run_grid_timeseries(spark, f_60m, "60min", OUT_DIR)
        print(f"  Done 60min: rows={res_60m['raw_rows']:,}, time={res_60m['elapsed_seconds']}s", flush=True)

        print("[3/3] Running PySpark pipeline on time_series_15min_singleindex.csv (106.9 MB)...", flush=True)
        res_15m = run_grid_timeseries(spark, f_15m, "15min", OUT_DIR)
        print(f"  Done 15min: rows={res_15m['raw_rows']:,}, time={res_15m['elapsed_seconds']}s", flush=True)

        total_sec = round(time.time() - total_t0, 2)
        total_mb = round(res_1m["csv_size_mb"] + res_60m["csv_size_mb"] + res_15m["csv_size_mb"], 2)
        report = {
            "run_at_utc": datetime.now(timezone.utc).isoformat(),
            "platform": platform.platform(),
            "spark_version": spark.version,
            "spark_master": "local[8]",
            "driver_memory": "8g",
            "total_input_mb": total_mb,
            "total_input_gb": round(total_mb / 1024.0, 3),
            "total_pipeline_seconds": total_sec,
            "throughput_mb_per_sec": round(total_mb / max(total_sec, 0.1), 2),
            "household_1min": res_1m,
            "grid_60min": res_60m,
            "grid_15min": res_15m,
        }
        report_json = OUT_DIR / "bigdata_run_report.json"
        report_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        report_html = OUT_DIR / "bigdata_report.html"
        write_html_report(report, report_html)
        print(f"\nPIPELINE COMPLETE in {total_sec}s ({report['throughput_mb_per_sec']} MB/s)", flush=True)
        print(f"Report JSON: {report_json}", flush=True)
        print(f"Report HTML: {report_html}", flush=True)
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

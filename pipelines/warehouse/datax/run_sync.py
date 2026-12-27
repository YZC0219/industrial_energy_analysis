"""Render and run a DataX MySQL→HDFS job without putting passwords in source control."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

TABLES = {
    "fact_energy_consumption": ("ods_energy_consumption", "incremental", [
        ("id","bigint"),("record_date","date"),("workshop_code","string"),("energy_code","string"),
        ("consumption","string"),("unit","string"),("unit_price","string"),("cost","string"),
        ("record_status","string"),("avg_temperature","string"),("data_source","string"),
        ("is_production_day","tinyint"),("updated_at","timestamp"),("is_deleted","tinyint")]),
    "fact_production": ("ods_production", "full", [("record_date","date"),("workshop_code","string"),("output_qty","string"),("output_unit","string")]),
    "dim_workshop": ("ods_workshop", "full", [("workshop_code","string"),("workshop_name","string"),("process_type","string"),("is_continuous","tinyint"),("output_unit","string"),("area_m2","string"),("manager","string")]),
    "dim_energy_type": ("ods_energy_type", "full", [("energy_code","string"),("energy_name","string"),("unit","string"),("std_coal_factor","string"),("co2_factor","string"),("reference_price","string")]),
    "dim_calendar": ("ods_calendar", "full", [("calendar_date","date"),("year","smallint"),("quarter","tinyint"),("month","tinyint"),("year_month","string"),("day_of_week","tinyint"),("weekday_name","string"),("is_weekend","tinyint"),("holiday_name","string"),("is_holiday","tinyint")]),
}


def validate_probe_destination(database: str, jdbc_url: str, stage_path: str) -> str:
    """Require matching isolated MySQL and HDFS destinations for a probe run."""
    match = re.fullmatch(r"energy_datax_probe_([0-9]{8})", database)
    cdc = re.fullmatch(r'energy_cdc_business_probe_([0-9]{14})', database)
    if not match and not cdc:
        raise ValueError("Unsupported isolated DataX or CDC probe database")
    expected_source = (f"industrial_energy_datax_probe_{match[1]}" if match else
                       f'industrial_energy_cdc_business_{cdc[1]}')
    source = jdbc_url.split("?", 1)[0].rsplit("/", 1)[-1]
    if source != expected_source:
        raise ValueError(f"probe JDBC URL must point to {expected_source}")
    if stage_path.rstrip("/") != f"/warehouse/{database}":
        raise ValueError(f"probe HDFS stage path must be /warehouse/{database}")
    return database


def render(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace("${" + key + "}", value)
    unresolved = [part.split("}", 1)[0] for part in text.split("${")[1:]]
    if unresolved:
        raise ValueError(f"未提供 DataX 参数: {unresolved}")
    json.loads(text)
    return text


def apply_hdfs_replication(payload: str, replication: str | None) -> str:
    """Override this job's HDFS client setting only when explicitly configured."""
    if replication is None:
        return payload
    if not re.fullmatch(r"[0-9]{1,3}", replication) or not 1 <= int(replication) <= 512:
        raise ValueError("HDFS_REPLICATION must be an integer from 1 to 512")
    job = json.loads(payload)
    for content in job["job"]["content"]:
        writer = content["writer"]
        if writer["name"] == "hdfswriter":
            config = writer["parameter"].setdefault("hadoopConfig", {})
            if not isinstance(config, dict):
                raise ValueError("DataX hadoopConfig must be an object")
            config["dfs.replication"] = str(int(replication))
    return json.dumps(job, ensure_ascii=False)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--table", choices=TABLES, required=True)
    p.add_argument("--biz-date", required=True)
    p.add_argument("--window-start")
    p.add_argument("--window-end")
    p.add_argument("--full", action="store_true", help="能耗事实首次初始化时使用全量抽取")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--probe-database", help="仅向同名隔离 Hive 库同步，禁止复用生产 HDFS 路径")
    p.add_argument("--skip-recover", action="store_true",
                   help="隔离探针由同一 Spark 进程恢复分区，避免嵌入式 metastore 锁冲突")
    args = p.parse_args()
    target, default_mode, columns = TABLES[args.table]
    mode = "full" if args.full else default_mode
    if args.full and args.table != "fact_energy_consumption":
        p.error("--full 只用于能耗事实首次初始化；其他表本身已是全量快照")
    if mode == "incremental" and (not args.window_start or not args.window_end):
        p.error("增量同步必须同时提供 --window-start 与 --window-end")
    if args.skip_recover and not args.probe_database:
        p.error("--skip-recover 只能与 --probe-database 同用")
    vals = {
        "MYSQL_USER": os.environ["MYSQL_USER"],
        "MYSQL_PASSWORD": os.environ["MYSQL_PASSWORD"],
        "MYSQL_JDBC_URL": os.getenv("MYSQL_JDBC_URL", "jdbc:mysql://mysql:3306/industrial_energy"),
        "HDFS_DEFAULT_FS": os.getenv("HDFS_DEFAULT_FS", "hdfs://namenode:8020"),
        "HIVE_STAGE_PATH": os.getenv("HIVE_STAGE_PATH", "/warehouse/energy_ods"),
        "SOURCE_TABLE": args.table, "TARGET_TABLE": target, "BIZ_DATE": args.biz_date,
        "TARGET_PARTITION": args.biz_date if args.table == "fact_energy_consumption" else "current",
        "WINDOW_START": args.window_start or "1970-01-01 00:00:00",
        "WINDOW_END": args.window_end or "2999-12-31 00:00:00",
        "TARGET_COLUMNS": json.dumps([{"name": n, "type": t} for n, t in columns]),
        # Quote every MySQL identifier; calendar columns such as year/month are reserved words.
        "SOURCE_COLUMNS": json.dumps([f"`{n}`" for n, _ in columns]),
        "SOURCE_COLUMN_SQL": ",".join(f"`{n}`" for n, _ in columns),
    }
    database = "energy_ods"
    if args.probe_database:
        database = validate_probe_destination(
            args.probe_database, vals["MYSQL_JDBC_URL"], vals["HIVE_STAGE_PATH"]
        )
    template = ROOT / "pipelines" / "warehouse" / "datax" / "jobs" / f"mysql_to_hive_{mode}.json"
    payload = render(template.read_text(encoding="utf-8"), vals)
    try:
        payload = apply_hdfs_replication(payload, os.getenv("HDFS_REPLICATION"))
    except ValueError as exc:
        p.error(str(exc))
    if args.dry_run:
        print(json.dumps(json.loads(payload), ensure_ascii=False, indent=2).replace(vals["MYSQL_PASSWORD"], "***"))
        return
    table = f"{database}.{target}"
    partition = vals["TARGET_PARTITION"]
    location = f"{vals['HIVE_STAGE_PATH']}/{target}/dt={partition}"
    temporary_directory = ROOT / 'tmp' / 'datax_jobs'
    temporary_directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False,
                                     dir=temporary_directory) as f:
        f.write(payload); job_path = f.name
    try:
        # DataX HDFS Writer requires the target directory to exist before prepare().
        subprocess.run([os.getenv("HDFS_BIN", "hdfs"), "dfs", "-fs", vals["HDFS_DEFAULT_FS"],
                        "-mkdir", "-p", location], check=True, cwd=ROOT)
        # DataX prints the job configuration. Never let its reader password enter logs.
        command = [os.getenv('DATAX_PYTHON', 'python'), os.getenv('DATAX_ENTRY', '/opt/datax/bin/datax.py'), job_path]
        password = vals['MYSQL_PASSWORD']
        variants = (password, json.dumps(password, ensure_ascii=False)[1:-1])
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding='utf-8', errors='replace')
        for line in process.stdout:
            for value in variants:
                if value:
                    line = line.replace(value, '***')
            print(line, end='', flush=True)
        if process.wait() != 0:
            raise RuntimeError('DataX failed; configuration passwords were redacted from logs')
        if not args.skip_recover:
            subprocess.run([os.getenv("SPARK_SQL", "spark-sql"), "-e",
                            f"ALTER TABLE {table} RECOVER PARTITIONS"], check=True, cwd=ROOT)
    finally:
        Path(job_path).unlink(missing_ok=True)


if __name__ == "__main__":
    main()

"""阶段一离线契约测试：解析配置并实际执行 DAG 定义，不要求 Hadoop/Airflow。"""
from __future__ import annotations
import csv
from pathlib import Path
import importlib.util
import json
import re
import sys
import types

import pytest

ROOT = Path(__file__).resolve().parents[1]

def text(path): return (ROOT/path).read_text(encoding="utf-8")

def load_module(name, path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod

def test_all_four_layers_have_declared_grain_and_partitions():
    ddl="\n".join(text(p) for p in ["infrastructure/hive/ddl/00_create_databases.sql","infrastructure/hive/ddl/01_ods.sql","infrastructure/hive/ddl/02_dwd.sql","infrastructure/hive/ddl/03_dws_ads.sql"])
    expected={"energy_ods":5,"energy_dwd":3,"energy_dws":2,"energy_ads":1}
    for db,count in expected.items():
        pattern=rf"CREATE\s+(?:EXTERNAL\s+)?TABLE\s+IF\s+NOT\s+EXISTS\s+{re.escape(db)}\."
        assert len(re.findall(pattern,ddl,re.I))==count
    assert ddl.count("PARTITIONED BY") == sum(expected.values())
    assert ddl.count("LOCATION '/warehouse/") == sum(expected.values()) + len(expected)
    assert "source_updated_at TIMESTAMP" in ddl
    assert "is_deleted TINYINT" in ddl
    ods=text("infrastructure/hive/ddl/01_ods.sql")
    assert ods.count("CREATE EXTERNAL TABLE") == ods.count("LOCATION '/warehouse/energy_ods/") == 5
    assert ods.count("STORED AS ORC") == 5

def test_datax_schema_preserves_timestamp_and_increment_is_half_open():
    mod=load_module("datax_run_sync", "pipelines/warehouse/datax/run_sync.py")
    _,mode,columns=mod.TABLES["fact_energy_consumption"]
    assert mode=="incremental"
    assert dict(columns)["updated_at"]=="timestamp"
    assert dict(columns)["is_deleted"]=="tinyint"
    assert dict(columns)["consumption"]=="string"          # DataX ORC writer 无 DECIMAL
    job=text("pipelines/warehouse/datax/jobs/mysql_to_hive_incremental.json")
    assert "updated_at >= '${WINDOW_START}' AND updated_at < '${WINDOW_END}'" in job
    assert '"password": "${MYSQL_PASSWORD}"' in job
    parsed=json.loads(job.replace('${MYSQL_USER}','u').replace('${MYSQL_PASSWORD}','p')
                      .replace('${SOURCE_COLUMN_SQL}','`id`').replace('${SOURCE_TABLE}','t')
                      .replace('${WINDOW_START}','s').replace('${WINDOW_END}','e')
                      .replace('${MYSQL_JDBC_URL}','jdbc:x').replace('${HDFS_DEFAULT_FS}','hdfs://x')
                      .replace('${HIVE_STAGE_PATH}','/w').replace('${TARGET_TABLE}','t')
                      .replace('${TARGET_PARTITION}','d').replace('${TARGET_COLUMNS}','[]'))
    reader=parsed['job']['content'][0]['reader']['parameter']
    assert 'querySql' not in reader and 'querySql' in reader['connection'][0]
    runner=text("pipelines/warehouse/datax/run_sync.py")
    import ast
    tree = ast.parse(runner)
    mkdir_calls = [node.lineno for node in ast.walk(tree)
                   if isinstance(node, ast.Constant) and node.value == "-mkdir"]
    python_config = [node.lineno for node in ast.walk(tree)
                     if isinstance(node, ast.Constant) and node.value == "DATAX_PYTHON"]
    assert mkdir_calls and python_config and min(mkdir_calls) < min(python_config)
    assert '"-fs", vals["HDFS_DEFAULT_FS"]' in runner
    dwd=text("infrastructure/spark/sql/10_dwd_energy.sql")
    assert "cast(f.consumption AS decimal(16,3))" in dwd
    assert "cast(f.unit_price AS decimal(12,4))" in dwd
    assert "coalesce(f.is_deleted,0)=1" in dwd
    assert "is_deleted" in dwd

def test_late_correction_is_merged_into_business_date_partition():
    dwd=text("infrastructure/spark/sql/10_dwd_energy.sql")
    assert "OR f.dt='${biz_date}'" in dwd                    # 增量读同步批次，全量读完整 ODS
    assert "batch_id='${biz_date}'" in dwd
    assert "f.record_date='${biz_date}'" not in dwd         # 不丢历史业务日期
    assert "JOIN impacted i ON d.dt=cast(i.record_date AS string) AND d.record_date=i.record_date" in dwd
    assert "UNION ALL" in dwd                               # 旧快照 + 新版本
    assert "ORDER BY source_updated_at DESC,source_priority DESC" in dwd
    cleanup="DROP IF EXISTS PARTITION (run_dt='${biz_date}',batch_id='${biz_date}')"
    assert cleanup in dwd
    assert dwd.index(cleanup) < dwd.index("WITH incoming AS") < dwd.index("INSERT OVERWRITE TABLE")
    assert "FROM (\nWITH incoming AS" not in dwd             # Hive 不支持子查询块内 WITH
    assert "PARTITION (dt)" in dwd and "target_dt" in dwd  # 动态覆盖业务分区
    for path in ("infrastructure/spark/sql/20_dws.sql","infrastructure/spark/sql/30_ads.sql"):
        sql=text(path)
        assert "dwd_energy_consumption_merge_stage" in sql  # 受影响日期继续向下传播
        assert "PARTITION(dt)" in sql
        assert "WHERE batch_id='${biz_date}'" in sql
    dws=text("infrastructure/spark/sql/20_dws.sql")
    assert "coalesce(e.is_deleted,0)=0" in dws
    assert "CASE WHEN coalesce(e.is_deleted,0)=0 THEN e.cost ELSE 0 END" in dws
    assert "WHERE coalesce(x.is_deleted,0)=0" in text("tools/check_hive_quality.py")
    assert "WHERE f.is_deleted = 0" in text("infrastructure/mysql/create_table.sql")
    assert "ensure_hive_soft_delete_schema" in text("pipelines/orchestration/energy_pipeline_dag.py")

def test_each_fact_transform_is_overwrite_and_partition_pruned():
    dwd=text("infrastructure/spark/sql/10_dwd_energy.sql")
    assert dwd.count("INSERT OVERWRITE TABLE") == 3
    assert "batch_id='${biz_date}'" in dwd
    dws=text("infrastructure/spark/sql/20_dws.sql")
    assert dws.count("INSERT OVERWRITE TABLE") == 2
    assert "PARTITION(year_month)" in dws
    assert "FROM energy_dws.dws_workshop_energy_day d" in dws
    assert "GROUP BY d.year_month,d.workshop_code" in dws
    assert "WHERE '${load_mode}'='full'" in dws
    ads=text("infrastructure/spark/sql/30_ads.sql")
    assert ads.count("INSERT OVERWRITE TABLE") == 1
    impacted=r"d\.dt\s+IN\s*\(\s*SELECT\s+DISTINCT\s+target_dt\s+FROM\s+energy_dwd\.dwd_energy_consumption_merge_stage\s+WHERE\s+batch_id='\$\{biz_date\}'\s*\)"
    assert re.search(impacted,ads,re.I)
    assert "GROUP BY d.record_date" in ads
    assert ads.count("FROM energy_dws.dws_workshop_energy_day d") == 1
    assert "WHERE '${load_mode}'='full'" in ads

def test_full_load_reads_all_ods_batches_but_tracks_this_run():
    dwd=text("infrastructure/spark/sql/10_dwd_energy.sql")
    assert "('${load_mode}'='full' OR f.dt='${biz_date}')" in dwd
    assert "cast('${biz_date}' AS string) batch_id" in dwd
    assert "WHERE batch_id='${biz_date}'" in dwd
    assert "PARTITION (run_dt,batch_id)" in dwd
    runner=text("infrastructure/spark/run_sql.py")
    assert "--load-mode" in runner
    assert "cwd=ROOT" in runner
    quality=text("tools/check_hive_quality.py")
    assert "cwd=ROOT" in quality
    assert "SELECT DISTINCT record_date,workshop_code,energy_code" in quality
    assert "production_unique" in quality
    assert "dws_partition_coverage" in quality

def test_datax_templates_render_to_valid_json():
    mod=load_module("datax_render", "pipelines/warehouse/datax/run_sync.py")
    common={"MYSQL_USER":"u","MYSQL_PASSWORD":"p","MYSQL_JDBC_URL":"jdbc:mysql://x/db",
            "HDFS_DEFAULT_FS":"hdfs://x","HIVE_STAGE_PATH":"/w","SOURCE_TABLE":"t",
            "TARGET_TABLE":"t","BIZ_DATE":"2025-01-01","TARGET_PARTITION":"2025-01-01","WINDOW_START":"2025-01-01 00:00:00",
            "WINDOW_END":"2025-01-02 00:00:00","TARGET_COLUMNS":"[]"}
    common["SOURCE_COLUMNS"]="[]"; common["SOURCE_COLUMN_SQL"]="id"
    for name in ("full","incremental"):
        rendered=mod.render(text(f"pipelines/warehouse/datax/jobs/mysql_to_hive_{name}.json"),common)
        config=json.loads(rendered)
        assert config["job"]["content"]
        writer=config["job"]["content"][0]["writer"]["parameter"]
        assert writer["fileType"]=="orc"
        assert len(writer["fieldDelimiter"])==1

def test_datax_quotes_mysql_identifiers_including_reserved_words():
    runner=text("pipelines/warehouse/datax/run_sync.py")
    assert 'json.dumps([f"`{n}`" for n, _ in columns])' in runner
    assert '",".join(f"`{n}`" for n, _ in columns)' in runner

def test_airflow_dependency_graph_is_complete(monkeypatch):
    registry={}
    class Node:
        def __init__(self,task_id,**kwargs): self.task_id=task_id; self.downstream=set(); self.kwargs=kwargs; registry[task_id]=self
        def link(self,other):
            targets=other if isinstance(other,list) else [other]
            for target in targets: self.downstream.add(target.task_id)
            return other
        def __rshift__(self,other): return self.link(other)
        def __rrshift__(self,other):
            for source in (other if isinstance(other,list) else [other]): source.link(self)
            return self
    class FakeDAG:
        def __init__(self,*args,**kwargs): self.kwargs=kwargs
        def __enter__(self): return self
        def __exit__(self,*args): return False
    airflow=types.ModuleType("airflow"); airflow.DAG=FakeDAG
    operators=types.ModuleType("airflow.operators")
    bash=types.ModuleType("airflow.operators.bash"); bash.BashOperator=Node
    monkeypatch.setitem(sys.modules,"airflow",airflow)
    monkeypatch.setitem(sys.modules,"airflow.operators",operators)
    monkeypatch.setitem(sys.modules,"airflow.operators.bash",bash)
    load_module("energy_pipeline_contract", "pipelines/orchestration/energy_pipeline_dag.py")
    expected={
      "generate_raw_data":{"clean_data"},
      "clean_data":{"quality_batch"},
      "quality_batch":{"quality_energy_coverage"},
      "quality_energy_coverage":{"reconcile_stream_batch"},
      "reconcile_stream_batch":{"ensure_mysql_soft_delete_schema","ensure_hive_soft_delete_schema","run_phase2"},
      "ensure_mysql_soft_delete_schema":{"load_warehouse"},
      "ensure_hive_soft_delete_schema":{"sync_ods_energy_incremental","build_dwd"},
      "load_warehouse":{"run_analysis","sync_ods_dimensions","sync_ods_energy_incremental"},
      "run_analysis":{"build_report"},
      "sync_ods_dimensions":{"build_dwd"}, "sync_ods_energy_incremental":{"build_dwd"},
      "build_dwd":{"quality_dwd"}, "quality_dwd":{"build_dws"},
      "build_dws":{"quality_dws"}, "quality_dws":{"build_ads"},
      "run_phase2":{"run_deep_validation"},
    }
    assert {k:v.downstream for k,v in registry.items() if v.downstream}==expected
    assert {"sync_ods_dimensions", "sync_ods_energy_incremental"} <= registry["load_warehouse"].downstream
    def reaches(start, destination):
        seen=set()
        pending=[start]
        while pending:
            current=pending.pop()
            if current==destination: return True
            if current not in seen:
                seen.add(current)
                pending.extend(registry[current].downstream)
        return False
    assert reaches("ensure_mysql_soft_delete_schema", "sync_ods_energy_incremental")
    assert reaches("ensure_hive_soft_delete_schema", "sync_ods_energy_incremental")
    for task_id in ("sync_ods_dimensions", "sync_ods_energy_incremental", "build_dwd",
                    "quality_dwd", "build_dws", "quality_dws", "build_ads"):
        command = registry[task_id].kwargs["bash_command"]
        assert "LAKEHOUSE_ENABLED" in command
        assert "LAKEHOUSE_EXECUTION_MODE" in command
        assert "tools/run_remote_lakehouse.py --command" in command
    assert "ENERGY_ALERT_WEBHOOK" in text("pipelines/orchestration/energy_pipeline_dag.py")
    dag_source=text("pipelines/orchestration/energy_pipeline_dag.py")
    assert "STREAM_RECON_ENABLED" in dag_source
    assert "--batch-timezone \\\"$STREAM_RECON_BATCH_TIMEZONE\\\"" in dag_source
    assert "--required-schema-version 1" in dag_source
    assert "--report output/stream_batch_reconciliation_{{ ds_nodash }}.json" in dag_source

def test_full_snapshots_use_one_stable_partition():
    runner=text("pipelines/warehouse/datax/run_sync.py")
    assert 'args.biz_date if args.table == "fact_energy_consumption" else "current"' in runner
    dwd=text("infrastructure/spark/sql/10_dwd_energy.sql")
    assert dwd.count("dt='current'") == 5


def _daily_inputs(directory):
    """Q28 and Q29 give two independent daily totals without a cluster."""
    import pandas as pd

    baseline = ROOT / "tests/baseline"
    keys = ["record_date", "workshop_code"]
    names = {"日期": "record_date", "车间编码": "workshop_code", "综合能耗_tce": "tce",
             "折标煤_tce": "tce", "能源费用_元": "cost_yuan", "费用_元": "cost_yuan",
             "碳排放_tCO2": "co2_t", "单位产品能耗_kgce": "unit_energy_kgce"}
    daily = pd.read_csv(next(baseline.glob("Q28_*.csv"))).rename(columns=names)
    detail = pd.read_csv(next(baseline.glob("Q29_*.csv"))).rename(columns=names)
    metrics = ["tce", "co2_t", "cost_yuan"]
    grouped = detail.groupby(keys, as_index=False)[metrics].sum()
    frame = grouped.merge(daily[keys + ["产量"]], on=keys, validate="one_to_one")
    frame["unit_energy_kgce"] = frame["tce"] * 1000 / frame.pop("产量").replace(0, float("nan"))
    frame.to_csv(directory / "pandas_daily.csv", index=False)
    snapshot = daily[keys + metrics + ["unit_energy_kgce"]]
    snapshot.to_csv(directory / "mysql_daily.csv", index=False)
    # Simulate differently ordered input. This does not execute Spark.
    snapshot.iloc[::-1].to_csv(directory / "spark_daily.csv", index=False)


def _compare(directory, tmp_path, monkeypatch, expected_exit=0):
    from tools import compare_engine_results

    target = tmp_path / "comparison.json"
    args = ["compare", "--keys", "record_date,workshop_code", "--report", str(target),
            "--metrics", "tce,co2_t,cost_yuan,unit_energy_kgce"]
    for engine in ("pandas", "mysql", "spark"):
        args.extend(["--" + engine, str(directory / f"{engine}_daily.csv")])
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as exc:
        compare_engine_results.main()
    assert exc.value.code == expected_exit
    return json.loads(target.read_text(encoding="utf-8"))


def test_checked_in_cluster_evidence_is_internally_consistent(tmp_path, monkeypatch, phase1_archive,
                                                              contract_record):
    directory = phase1_archive / "warehouse" if phase1_archive else tmp_path
    if not phase1_archive:
        _daily_inputs(directory)
    comparison = _compare(directory, tmp_path, monkeypatch)
    if phase1_archive:
        original = json.loads((directory / "engine_comparison.json").read_text(encoding="utf-8"))
        assert original["rows"] == comparison["rows"]
        assert original["atol"] == comparison["atol"]
        comparison = original
    assert comparison["rows"] == {"pandas":5848,"mysql":5848,"spark":5848}
    assert all(item["key_equal"] and item["passed"]
               for item in comparison["comparisons"].values())
    assert max(max(item["max_abs_diff"].values())
               for item in comparison["comparisons"].values()) <= comparison["atol"]

    for name in ("pandas_daily.csv","mysql_daily.csv","spark_daily.csv"):
        with (directory / name).open(encoding="utf-8",newline="") as handle:
            rows=list(csv.DictReader(handle))
        assert len(rows)==5848
        assert set(rows[0]) == {"record_date","workshop_code","tce","co2_t","cost_yuan","unit_energy_kgce"}

    validation = contract_record("correction", "warehouse/lakehouse_validation.json")
    late=validation["late_correction"]
    assert late["before"]["dwd_consumption"] != late["corrected"]["dwd_consumption"]
    assert late["restored"]["dwd_consumption"] == late["before"]["dwd_consumption"]
    assert late["restored"]["dws_tce"] == late["before"]["dws_tce"]
    assert late["restored"]["ads_tce"] == late["before"]["ads_tce"]
    assert late["quality_gates_passed_after_correction"]
    assert late["quality_gates_passed_after_restore"]

    performance = contract_record("spark_performance", "warehouse/spark_performance.jsonl")
    successful_full={row["job"] for row in performance
                     if row["biz_date"]=="2025-12-31" and row["exit_code"]==0}
    assert successful_full == {"spark/sql/10_dwd_energy.sql","spark/sql/20_dws.sql","spark/sql/30_ads.sql"}


def test_daily_comparison_rejects_changed_cost(tmp_path, monkeypatch):
    import pandas as pd

    _daily_inputs(tmp_path)
    path = tmp_path / "spark_daily.csv"
    daily = pd.read_csv(path)
    daily.loc[0, "cost_yuan"] += 1
    daily.to_csv(path, index=False)
    result = _compare(tmp_path, tmp_path, monkeypatch, expected_exit=1)
    assert result["comparisons"]["mysql"]["passed"] is True
    assert result["comparisons"]["spark"]["passed"] is False

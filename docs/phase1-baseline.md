# PR-01 兼容性基线

本机记录日期为 2026-12-24。基准为 HEAD `7548bde` 加上运行前的实际工作树，含 14 个已修改文件、90 个缺失的受控文件和 4 个未跟踪项。干净检出 HEAD 可能得到不同结果。

## 离线验收结果

Windows，Python 3.13.2，pytest 9.1.1。执行 `python -m pytest -q`，沿用 `pytest.ini` 的 `-m "not db"`。下表中未选中项不算跳过。未测试 Python 3.12、MySQL、实际浏览器或端口监听。

| 套件 | 通过 | 失败 | 跳过 | 未选中 | 警告 | 耗时 | 退出码 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 原有完整离线套件 | 494 | 1 | 0 | 80 | 8 | 123.59 秒 | 1 |
| 含 PR-01 的完整离线套件 | 507 | 1 | 0 | 80 | 8 | 133.75 秒 | 1 |
| 单独运行三个新增文件 | 13 | 0 | 0 | 0 | 0 | 16.43 秒 | 0 |
| 原有重点回归 75 项加新增 13 项 | 88 | 0 | 0 | 0 | 0 | 73.61 秒 | 0 |

两组完整运行唯一失败项均为 `tests/test_alert_outbox.py::test_kafka_evidence_rejects_stale_and_incomplete_reports`。读取 `output/extensions/kafka_outbox_runtime.json` 时发生 FileNotFoundError，该文件属于运行前缺失的 90 个受控文件。未恢复、伪造证据或跳过该测试。现有基线仍为红色，后续须按失败用例和原因比较，不能仅比较失败数量。8 条警告来自 PySpark 对 distutils 版本比较的弃用提示。

对比两组 pytest 缓存的 nodeids 和 lastfailed，原有 495 个用例全部保留，新增 13 个，失败集合一致。

## 环境与排查记录

- 原环境首次运行在收集阶段退出，退出码 2，11.91 秒。缺少 `paramiko` 导致 `tests/test_cluster_pipeline.py` 收集错误，缺少 `duckdb` 导致 `tests/test_declarative_clean.py:15` 跳过。共 1 个收集错误、1 个跳过、80 个未选中，未进入用例执行。
- 使用仓库已声明的 paramiko 3.5.0、duckdb 1.4.4，在 D 盘临时依赖目录同时补齐 bcrypt 5.1.0、PyNaCl 1.6.2。原始 Python 安装和项目依赖文件保持原样。
- 补依赖后，未配置独立 Git 索引的首次完整运行得到 493 通过、2 失败、80 未选中、8 警告。除 Kafka 外，`tests/test_phase4_archive.py::test_phase4_document_evidence_is_tracked_by_git` 调用 Git 返回 128。已核对原索引确实跟踪四份 Phase 4 证据。为副本提供独立索引后重新验证，采用上表结果。
- 原有夹具会整体备份和还原 `data/` 和 `output/`。在 D 盘使用独立物理副本，包含当时在盘的 Git 文件、未跟踪源码和数据目录，不复制根目录 `.env`。保持原先 90 个文件缺失，不从 HEAD 补齐。两组分别在 `tmp/pr01-085052/old` 和 `tmp/pr01-085052/repo` 执行。Git 跟踪检查使用副本内的索引，没有对原仓库暂存、提交或回退。
- 运行日志在本地 `tmp/pr01-085052/` 下，包括 `before.log`、`original.log`、`baseline.log`、`after.log`、`contracts.log`、`negative.log`、`focused.log`。日志与临时依赖不纳入 Git。

## 契约内容

- 报告以 `tests/baseline` 的 CSV 为输入。锁定 2024-01 至 2025-12 共 731 天、8 个车间、6 类能源、63,759.63 tce、剔除公用工程后 46,400.52 tce、费用 215,364,002.57 元、碳排放 156,783.46 tCO₂。锁定现有字段 `derived.utility_ratio` 的实际值 72.8，表示剔除公用工程后保留的能耗占比。公用工程自身约占 27.2%。
- 单耗 5,117 个点、258 个超限点，固定阈值、产量基线、两者同时检出分别为 258、59、35，CUSUM 报警 79 天共 12 段。校验月份顺序、车间编码、核心数组规模以及 HTML 内嵌 JSON 与构建结果的一致性。仅归一化 `generated_at`、`source_path` 和 `output_path` 的值。业务日期参与比较。
- 保留报告实际使用的 `/*__DATA__*/` 定位标记，检查无其他未替换的模板注释，语义和分析契约必须为非空 JSON 对象。
- API 通过 TestClient 固定 15 个公开路径及方法、5 个隐藏页面、3 个隐藏静态资源、指标参数和核心响应字段，覆盖 200、404、422 和报告缺失时的 503。
- 命令行通过子进程检查 4 个脚本、诊断启动模块的帮助参数。验证 `src.api:app`、核心脚本入口、报告模块两种导入路径及默认目标路径。不会触发装载或建库。

## 验收命令

在具有当前工作树输入、Git 索引和完整依赖的隔离副本根目录执行。设置 TEMP、TMP、TMPDIR、PYTHONPYCACHEPREFIX 到 D 盘独立目录。若复用本次临时依赖，设置 PYTHONPATH 指向 `D:\industrial_energy_analysis\tmp\pr01-085052\deps`。

```powershell
$env:ENERGY_DATA_BACKEND = "csv"
$env:ENERGY_OUTPUT_DIR = "$PWD\output"
python -m pytest -q
python -m pytest -q tests/test_report_contract.py tests/test_api_contract.py tests/test_legacy_entrypoints.py
python src/make_report.py --help
python -c "from src.api import app; print(app.title)"
```

报告帮助命令成功显示 `--input-dir`、`--output`。应用标题为 `Industrial Energy Analysis API`。

## 反向验证

在一次性 Python 进程中包装 `src.make_report.build`，仅将返回对象的 `totals.tce` 从 63759.63 改为 63759.64，再执行报告契约。pytest 在 `_check_business_data` 中精确报告该字段差异，1 项失败，退出码 1。没有改动磁盘上的源码、测试或样本，进程退出后注入失效。在独立进程中复跑原有 75 项和全部新增 13 项，88 项全部通过。

## 原有离线用例分布

按原有套件实际选中用例统计，所有文件的跳过数均为 0。详细用例 ID 见本次临时目录 `old/.pytest_cache/v/cache/nodeids`。

| 文件 | 通过 | 失败 |
|---|---:|---:|
| `tests/test_alert_outbox.py` | 17 | 1 |
| `tests/test_analysis_formulas.py` | 53 | 0 |
| `tests/test_api.py` | 22 | 0 |
| `tests/test_artifact_verifiers.py` | 2 | 0 |
| `tests/test_bi_contract.py` | 5 | 0 |
| `tests/test_browser_semantics.py` | 4 | 0 |
| `tests/test_cdc_business_bridge.py` | 5 | 0 |
| `tests/test_cdc_duplicate_experiment.py` | 6 | 0 |
| `tests/test_cdc_scheduler_isolation.py` | 2 | 0 |
| `tests/test_clean_data.py` | 53 | 0 |
| `tests/test_cluster_pipeline.py` | 1 | 0 |
| `tests/test_data_quality.py` | 5 | 0 |
| `tests/test_datax_probe_destination.py` | 14 | 0 |
| `tests/test_datax_to_ads_evidence.py` | 1 | 0 |
| `tests/test_declarative_clean.py` | 1 | 0 |
| `tests/test_depth_extensions.py` | 9 | 0 |
| `tests/test_device_simulator.py` | 13 | 0 |
| `tests/test_diagnostics.py` | 14 | 0 |
| `tests/test_extension_sinks.py` | 3 | 0 |
| `tests/test_extensions.py` | 10 | 0 |
| `tests/test_hive_scale_probe.py` | 7 | 0 |
| `tests/test_hive_soft_delete_runtime.py` | 5 | 0 |
| `tests/test_import_mysql_helpers.py` | 7 | 0 |
| `tests/test_input_guard_regressions.py` | 45 | 0 |
| `tests/test_isolated_datax_sync.py` | 3 | 0 |
| `tests/test_isolated_lakehouse_replay.py` | 5 | 0 |
| `tests/test_kafka_snapshot_reconciliation.py` | 4 | 0 |
| `tests/test_lakehouse_ssh_smoke_evidence.py` | 1 | 0 |
| `tests/test_metabase_semantics.py` | 5 | 0 |
| `tests/test_metric_dictionary.py` | 20 | 0 |
| `tests/test_ml_pipeline.py` | 24 | 0 |
| `tests/test_mysql_cdc_probe.py` | 2 | 0 |
| `tests/test_mysql_cdc_readiness.py` | 6 | 0 |
| `tests/test_mysql_source.py` | 3 | 0 |
| `tests/test_outbox_operations.py` | 5 | 0 |
| `tests/test_phase4_archive.py` | 3 | 0 |
| `tests/test_pipeline_dashboard.py` | 13 | 0 |
| `tests/test_remote_lakehouse.py` | 16 | 0 |
| `tests/test_report_delivery.py` | 16 | 0 |
| `tests/test_report_evidence.py` | 2 | 0 |
| `tests/test_semantic_consumers.py` | 4 | 0 |
| `tests/test_semantic_metric_validation.py` | 12 | 0 |
| `tests/test_soft_delete_contract.py` | 4 | 0 |
| `tests/test_spark_scale_benchmark.py` | 3 | 0 |
| `tests/test_stage1_architecture.py` | 10 | 0 |
| `tests/test_stream_batch_reconciliation.py` | 13 | 0 |
| `tests/test_streaming_contract.py` | 16 | 0 |

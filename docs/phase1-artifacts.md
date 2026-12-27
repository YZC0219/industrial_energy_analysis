# PR-11 历史产物管理

从 Gate C 的 `a32fbe9` 开始核对。[原始盘点表](phase1-output.csv)保留盘点当时的状态。
[迁移清单](../experiments/evidence/phase1/manifest.csv)只登记在盘的 101 项，列出原路径、类别、目标路径、字节数和 SHA-256。

| 类别 | 数量 | 位置与用途 |
| --- | ---: | --- |
| 测试样本 | 2 | [Kafka 消息](../tests/fixtures/)保留原始字节，用于有界导出和流批对账 |
| 验收证据 | 88 | [仓库归档](../experiments/evidence/phase1)按 CDC 50、数仓 16、流处理 10、BI 10、模型与归因 2 分组 |
| 受控归档 | 11 | 9 个压缩包和 2 份日志在仓库外，清单的 `files/` 相对于受控目录 |
| 工作树缺失，暂缓处理 | 90 | Git 路径和内容保持原状，含测试样本 5、演示数据 20、验收证据 62、临时产物 3 |

## 测试与复核

在项目根目录执行。普通离线测试可在完全没有 `output/` 和 `experiments/evidence/` 的副本中运行。

```bash
python -m pytest -q
python -m pytest -q tests --phase1-archive
python -m tools.phase1_archive
```

- 第一条命令使用[小样本](../tests/fixtures/contracts/README.md)、模拟接口和临时目录。Python 与 DuckDB 分别清洗同一原始输入，日表核对使用 Q28 和 Q29。测试不读取历史目录。
- 第二条命令在离线测试之外追加历史复核。它核对三引擎日表、CDC、流处理、数仓记录以及两组 BI 截图和 Git 跟踪状态，须在带 Git 索引的检出目录运行。缺证据会失败。两种模式都不会连接历史集群。
- 第三条命令根据原始盘点表检查登记范围、路径和归档字节。默认核验 2 份样本和 88 份证据，明确标出未检查的外部归档。原始报告内的文件名、路径及摘要保留采集时的内容，查找迁移后的文件请用清单。

数据库回归仍须在独立测试库完成本轮清洗、装载和查询导出后执行 `python -m pytest -q -m db`。历史报告不能代替当次数据库结果。

## 基准报告

Pages 构建先刷新本批模型、归因和清洗结果，再将以下命令生成的四份输入与已验证的基准数据合并。目标目录应为空或尚未创建，命令拒绝覆盖已有文件。

```bash
python -m tools.phase1_archive --report-dir tmp/phase1-report-inputs
```

该目录只含 `engine_comparison.json`、`lakehouse_validation.json`、`pandas_daily.csv` 和 `ml_deep_metrics.json`。基准复现时仍须提供相同口径的 Q 系列查询、当次 `ml_model_metrics.json`、`attribution_eval.json` 和清洗明细。发布前保留 Q01 与日表的对账检查。普通报告沿用指定输入目录，证据不完整时按原规则降级，其他周期不会自动读入历史证据。论文等使用当前运行结果的工具仍从 `output/` 读取本轮产物。

## 受控归档

本次原件保存在 D 盘仓库外的限权目录，依据原 Git 字节核验。两份日志另存工作树换行版本，便于还原本机原件。授权人员可对包含 `files/` 的目录执行只读校验。

```powershell
python -m tools.phase1_archive --archive-root $env:PHASE1_ARCHIVE_ROOT
```

请将 `PHASE1_ARCHIVE_ROOT` 指向获授权的归档根目录。校验会读取全部 11 项并核对长度和 SHA-256。仓库不保存访问凭据。若需在隔离环境执行历史导入重放，`tools.verify_mysql_import_replay` 支持同名的 `--archive-root` 参数。原始压缩包仍在旧路径时也可按旧方式运行。重放会创建数据库和用户，单纯核验归档只需上面的校验命令。

此次只调整分支当前版本，旧提交仍包含历史对象。共享备份位置、保留期限及恢复演练由归档负责人另行确认。后续单独核对 90 个缺失条目，确认用途和授权后再决定是否迁移或停止跟踪。

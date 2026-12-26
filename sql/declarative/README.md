# 四套清洗方案接到能迹

课程里的四套包装都可以用，数据换成 `data/raw_energy_data.csv`。不要改去洗 DOGE-USD 或 drinks。主调度仍然调用 `src/clean_data.py`，这里是同一口径的声明式实现。

| 方案 | 本项目里的文件 | 覆盖的步骤 |
|---|---|---|
| 声明式 SQL（DuckDB） | `energy_clean_duckdb.sql` | 日期、别名、去重、离群置空、中位数插补、费用重算、产量、日历 |
| Spark SQL | `energy_clean_spark.sql` | 与 DuckDB 相同，线性分位数手写，不靠近似百分位 |
| 模型生成规则 | `llm_rule_prompt.md` | 提示词只描述脏数据和处理顺序；可执行结果就是 DuckDB 那份 SQL |
| 流批一体（Flink） | `energy_clean_flink.sql` | 行级解析、别名、去重、负值、单位。离群和插补留在批 SQL |

ClickHouse 仍只服务分钟明细（`streaming/clickhouse.sql`）。这份 CSV 清洗用 DuckDB，不另起一个 ClickHouse 口径。

## 已经对上的结果

在项目根目录用当前 `clean_data.py` 对照 DuckDB：

| 项目 | 行数 |
|---|---|
| 原始记录 | 19,234 |
| 能源明细 | 19,006 |
| 产量明细 | 5,848 |
| 缺键剔除 | 0 |
| 业务键重复剔除 | 228 |

能源、产量、日期维表三份产物逐行一致，包括消耗量、单价、费用和节假日。测试是 `tests/test_declarative_clean.py`。

旧说明里的 18,972 行是早先「离群整行删除」的数字。当前程序把离群格子置空再插补，所以能源明细是 19,006 行。SQL 跟的是当前程序。

## DuckDB

先建目录。本机没有 `duckdb` 命令时，用项目里已经装到 D 盘的包启动，清洗语句本身没有 Python。

```powershell
New-Item -ItemType Directory -Force -Path output/declarative | Out-Null
$env:PYTHONPATH = 'D:\industrial_energy_analysis\dependencies\duckdbpkg'
python -c "import duckdb; duckdb.connect().execute(open(r'sql/declarative/energy_clean_duckdb.sql', encoding='utf-8').read())"
```

装有命令行客户端时，在项目根目录执行 `duckdb -c ".read sql/declarative/energy_clean_duckdb.sql"`。

产物在 `output/declarative/`，不入库。

## Spark SQL

等 Ubuntu `192.168.21.131` 和 Ubuntu2 `192.168.21.132` 都在线后，在主节点把 SQL 里的 `__RAW_CSV__`、`__OUT_DIR__` 换成 `file://` 绝对路径，再执行：

```bash
source /home/yzc/energy-cluster-20261103/env.sh
spark-sql --master spark://192.168.21.131:7077 -f energy_clean_spark.sql
```

2MB 的 CSV 会落在一个分区里，`src_row` 才能跟文件顺序一致。跑完后与 `output/declarative/clean_energy.csv` 对行数、业务键和费用合计。这一步依赖集群，脚本在仓库里，还没有在本次开机上跑过。

## Flink

`energy_clean_flink.sql` 用批模式把 CSV 当有界流重放，提交方式与现有作业相同：`sql-client.sh -f`。现有 Flink 在本机 Docker（`tools/verify_power_runtime.py` 使用的 jobmanager），不在那两台 Hadoop 虚拟机上。

它的输出不是能源事实表。缺消耗量仍然是空，费用也没按量×价改写。全表 Q1/Q3 和中位数若在流上按窗口重算，会和夜间全量清洗不一致，所以这两步只放在 DuckDB / Spark SQL。

要把结果送进 Kafka 时，把落盘表改成 `energy-cleaned-rows`。不要写进现有的 `energy-events`，后面的质量路由假定编码已经合法。

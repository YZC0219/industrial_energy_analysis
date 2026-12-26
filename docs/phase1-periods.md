# PR-10 分析周期与报告生成

在仓库根目录执行以下命令。日期使用 `YYYY-MM-DD/YYYY-MM-DD`，包含首尾日。未提供周期参数时，基准期为 2024 年，对比期为 2025 年，保留旧 CSV 表头、`y2024`、`y2025` 和节能情景的 `report_year`。

## 复现默认报告

```powershell
$env:ENERGY_DATA_BACKEND = "csv"
python src/make_report.py --input-dir tests/baseline --output tmp/pr10/default.html
```

## 分析自定义周期

下面的示例使用原有示例数据，在闰年内分段比较。连接参数沿用 `MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_PWD`、`MYSQL_DB`。请显式设置端口，装载脚本和只读查询的历史默认端口分别为 3306 和 3307。

```powershell
$periods = @("--baseline-period", "2024-02-10/2024-02-28", "--comparison-period", "2024-02-29/2024-03-05")
$env:ENERGY_DATA_BACKEND = "mysql"
python src/make_report.py @periods --output tmp/pr10/live.html
```

需要离线复用时，可在已有装载流程中同时导出快照。下面第一条命令会按原有逻辑装载清洗数据并更新水位线，适用于测试库或已获准执行的装载任务。`--analysis-output-dir` 必须指向新的空目录。

```powershell
python src/import_mysql.py --full --run-analysis @periods --analysis-output-dir tmp/pr10/leap
$env:ENERGY_DATA_BACKEND = "csv"
python src/make_report.py @periods --input-dir tmp/pr10/leap --output tmp/pr10/offline.html
```

已有数据库且只需读取时，可在同一只读事务中导出 29 条查询，避免再次装载。

```python
from domain.energy.analysis_context import AnalysisContext, Period
from governance.export import export_all
from governance.mysql_source import connect

year = Period.parse("2025-01-01/2025-12-31")
context = AnalysisContext(None, year, year)
with connect() as connection:
    export_all(connection, "tmp/pr10/single", context=context)
```

```powershell
$env:ENERGY_DATA_BACKEND = "csv"
python src/make_report.py --analysis-period 2025-01-01/2025-12-31 --input-dir tmp/pr10/single --output tmp/pr10/single.html
```

## 周期与空值规则

- `--analysis-period` 控制总览、趋势、统计拟合和预警的取数范围。基准期须早于对比期，两者均须在分析期内。提供两段且省略分析期时，取基准期首日至对比期末日。中间间隔只进入分析期统计。
- 仅指定自定义分析期时，该区间也作为对比期，基准期留空。旧命令只传部分默认参数且与默认设置完全一致时，沿用原来的双年度报告。
- Q06 按期累计能耗。Q08 先截取每一期内的日记录，再对各月单耗取算术平均。跨月和同月分段均使用对应日期的产量。独立工具 `tools/phase5_energy_assessment.py` 接受相同参数，沿用周期总能耗除以周期总产量的口径。
- 无基准期或缺少基准单耗时，变化率和基线差额留空。基准单耗实测为零时仍可计算绝对差额，变化率留空。环比必须有相邻上月且上月能耗大于零。日均按有数据的自然日去重。
- 非默认周期的 Q06、Q08 使用基准期和对比期表头，保留原查询编号与文件名。情景估算取对比期与页面筛选的交集。无周期来源的历史证据和清洗台账不会挂到新报告。
- 自定义 CSV 快照需保留 `semantic_manifest.json`，导出与渲染使用相同参数。旧版无清单的 CSV 只支持默认周期。HTTP 语义接口按请求读取 `ENERGY_OUTPUT_DIR` 对应的 CSV 清单，MySQL 实时接口沿用默认周期。Python 的 `query` 和 `metric` 支持传入 `context`。
- 多年份库请通过上述入口运行周期查询，直接用 MySQL 执行 `sql/analysis.sql` 保留原始视图范围和默认对比列。报告目前按全厂生成，工厂、车间、设备 ID 参数仍会提示不支持。

<p align="center"><img src="docs/assets/energytrace-banner.svg" width="100%" alt="能迹 EnergyTrace——工业能源智能决策平台。模拟工厂 W05 车间 11 月能耗环比上升 29.44%。" /></p>

<p align="center">
  <a href="https://yzc0219.github.io/industrial_energy_analysis/"><strong>在线报告 ↗</strong></a> ·
  <a href="#本地试用">试用工作台</a> ·
  <a href="#快速开始">生成报告</a> ·
  <a href="README.en.md"><strong>English</strong></a>
</p>

**能迹 EnergyTrace** 用一家模拟工厂两年的数据，帮你看懂车间的能源账单。[在线报告](https://yzc0219.github.io/industrial_energy_analysis/)可以按月份、车间和能源品种查用量和费用。在新加的[决策工作台](#本地试用)里，你还可以查用量为什么涨了，试算换个时段能省多少电费，再回头看整改有没有效果。

## 能耗涨了 29.44%，全因增产吗？

2025 年 11 月，表面处理车间（W05）比上个月多用了 **41.92 吨标准煤（tce）**。生产记录显示，10 月停产了 8 天，11 月一天也没停。车间处理的面积从约 14.88 万平方米增至 17.97 万平方米。

如果每平方米的能耗跟 10 月一样，多处理的这部分面积就需要多用 **29.51 tce**。剩下的 **12.41 tce** 来自每平方米能耗的上升。要排查浪费，我会先从这部分查起。

[![决策工作台截图。W05 月能耗从 142.376 增至 184.296 tce，右侧分别列出产量和单耗变化的影响。](docs/assets/energytrace-decisions.png)](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/docs/工业能源智能决策平台.md)

查完这条预警，还可以在工作台里试试下面三步。

- **看下周用量。** 打开「7 日预测」，对照上周预测和实际用量差了多少，再看下周的能耗和费用。
- **换个时段算电费。** 在「移峰试算」里载入示例电价和负荷。每天产量和用电量都一样，调整开工时段后，电费从 3,610 元降到 2,750 元。省下的 860 元来自电价差。
- **回头看整改效果。** 建一张任务，记下负责人、措施和实施日期。按示例走完，系统会对照基准期和实施后各 28 天的数据。把产量差异算进去，节能量是 **−21.714601 tce**。这次复核发现，每平方米的能耗反而更高了。

## 本地试用

决策工作台在 [PR #1](https://github.com/YZC0219/industrial_energy_analysis/pull/1) 的开发分支上。准备好 Python 3.12 或 3.13，在终端里运行下面四行命令。演示自带数据，装好依赖就能用。

```bash
git clone --branch feat/energytrace-decision-workbench --single-branch https://github.com/YZC0219/industrial_energy_analysis.git energytrace-demo
cd energytrace-demo
python -m pip install -e ".[extensions]"
python -m apps.platform --demo
```

打开 [本地工作台](http://127.0.0.1:8020/decisions)，选「表面处理车间 · 2025-11」。想试试从新建任务到复核的全过程，可以照着[操作示例](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/docs/工业能源智能决策平台.md)走一遍。任务保存在本机，关掉页面后还能接着看。

## 在线报告里有什么

报告覆盖 **8 个车间、6 种能源、731 天**。下表汇总了模拟工厂 2024 至 2025 年的用能情况，复现时使用随机种子 `20240918`。

| 综合能耗 | 能源费用 | 碳排放 |
|---:|---:|---:|
| **63,759.63 tce** | **约 2.15 亿元** | **156,783.46 tCO₂** |

从停产日看，4 个间歇生产车间在 58 个停产日里仍花了约 **79.39 万元**。从全年看，按 2024 年的单耗和 2025 年的产量估算，2025 年节能量约 **731 tce**，对应约 **247 万元**毛收益，尚未扣除改造投入。

[查看各项指标怎么算](docs/指标字典.md) · [打开在线报告](https://yzc0219.github.io/industrial_energy_analysis/)

## 从清洗数据到跟踪整改

最初，我用 Python 清洗原始记录，装入 MySQL，再用 29 组 SQL 回答各车间用了多少能源、花了多少钱。做完报告后，我想继续追问，看到一条预警，下一步能做什么？

工作台沿用了报告里的数据和指标。它把查明细、算方案和记任务放在同一个应用里。想读代码，可以沿着下面这条线看。

| 想知道什么 | 从哪里读起 |
|---|---|
| 一条记录怎么变成报表上的数字？ | [清洗](src/clean_data.py) → [装载](src/import_mysql.py) → [SQL 分析](sql/) → [指标定义](governance/) |
| 切换年份和车间，报告跟着怎么变？ | [分析周期](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/domain/energy/analysis_context.py) → [报告读取、组装与渲染](https://github.com/YZC0219/industrial_energy_analysis/tree/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/apps/report) |
| 一条预警怎么变成整改记录？ | [工作台入口](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/apps/platform.py) → [用能分析](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/domain/energy/decision_analysis.py) → [任务与复核](https://github.com/YZC0219/industrial_energy_analysis/blob/52eb2a1a12ecad3324eb29f616a0191d2fbaae31/domain/energy/remediation.py) |

后两行链接指向工作台分支的代码。报告和 API 仍能通过 `src/make_report.py` 和 `src.api:app` 启动。

## 用 PySpark 处理 1.057 GB 公开数据

这次用的是 Open Power System Data（OPSD）公开的电表和电网记录。我用 PySpark 3.5.1 在本机（`local[8]`）完成清洗和汇总，耗时 **56.78 秒**，平均 **19.05 MB/s**。

其中，分钟级电表文件从 **850.7 MB** 的 CSV 转成 **100.89 MB** 的 Parquet，压缩比 **8.43 倍**。展开 24 块电表后，55,371,192 个观测单元里有 35,504,339 个空值。按分钟查出 3 次 `EXTREME_SPIKE`，按日汇总后标出 35 个 2σ 异常日。

[复现实验](bigdata_benchmark/README.md) · [查看原始运行记录](bigdata_benchmark/output/bigdata_run_report.json) · [查看 HTML 报告文件](bigdata_benchmark/output/bigdata_report.html)

## 两次让我改了代码的排查

**清洗完，为什么预警反而多了？** 一条记录里只有一个读数异常，我却把整行删了，导致按车间和日期汇总时，有 34 组记录少了一种能源。后来只把有问题的值置空，再按车间、能源和月份补齐。再跑一遍，缺少能源品种的记录从 34 组降到了 0 组。

**新数据已经入库，为什么报告没变？** 我从报表往回查，发现日期维表还停在旧日期。视图做 `INNER JOIN` 时，新记录全被过滤了。现在清洗时会按数据范围扩展日期维表，装载时再检查一次。

[看完整排查过程和回归测试](docs/问题发现与工程复盘.md)

## 快速开始

如果你想从头生成在线报告，用 `main` 分支，在项目根目录准备好 Python 3.12 和 MySQL 8.0+。先[设置数据库连接](docs/项目完整说明.md)，脚本会读取 `MYSQL_USER` 和 `MYSQL_PWD`。

首次运行请用空的练习库。`--init --full` 会重建表，后续增量更新只需运行 `python src/import_mysql.py`。

```bash
python -m pip install -r requirements.txt -r requirements-extensions.txt
python src/generate_data.py
python src/clean_data.py
python src/import_mysql.py --init --full --run-analysis
python src/make_report.py
```

打开 `output/report.html` 就能查看报告。

<details>
<summary><strong>启动诊断工作台和运行看板</strong></summary>

生成分析结果后运行下面的命令。

```bash
python -m uvicorn src.api:app --host 127.0.0.1 --port 8010
```

- [诊断工作台](http://127.0.0.1:8010/diagnostics)能筛选异常、查看依据、记录处理意见。没有配置模型时，可以直接查原始证据。[配置说明](docs/智能诊断工作台.md)
- [运行看板](http://127.0.0.1:8010/pipeline)能查上一次任务跑到了哪一步、哪些字段没对上、报告什么时候更新。已有 API 服务时，可另开终端运行 `python -m tools.collect_pipeline_status --interval 60`。单独启动看板并持续采集可用 `python -m tools.collect_pipeline_status --serve`。[运行说明](docs/数据管道运行看板.md)

</details>

<details>
<summary><strong>Docker / Airflow · 调度与结果检查</strong></summary>

```powershell
docker compose up -d --build
```

访问 <http://localhost:8080>，在 Airflow 中触发 `energy_pipeline`。Docker 数据位置按本机环境配置。详见[Windows 运行手册](docs/Windows_Docker_故障排查与答辩演示.md)。

```powershell
python -m pytest -q --basetemp D:/industrial_energy_analysis/tmp/pytest
# MySQL 已启动时，显式运行数据库测试
$env:MYSQL_PORT = "3307"
python -m pytest -m db -q --basetemp D:/industrial_energy_analysis/tmp/pytest_db
# 已生成报告时核验前端聚合
node tools/verify_filter.mjs
```

默认测试跳过 MySQL `db` 测试。项目保留了 29 组 SQL 的查询快照，方便改完代码后逐项对照。[查看流程](docs/测试文档.md)。

</details>

## 继续探索

| 想试什么 | 代码与说明 |
|---|---|
| 换一种方法清洗相同的 CSV | [DuckDB、Spark SQL 与 Flink SQL 对照](sql/declarative/README.md) |
| 让报告、API 和 BI 对同一指标算出相同结果 | [报告与 API](docs/语义层消费迁移_报告与API.md) · [Metabase](docs/Metabase语义层迁移.md) · [前端公式](docs/分析公式接入原报告入口.md) |
| 看告警服务中断后怎样恢复 | [Kafka、Redis 与告警重试](docs/告警与整体验收复验_20261004.md) |
| 查看历史快照，试算设备排程 | [快照审计与排程](docs/工业数据生命周期_四方向扩展.md) |

<details>
<summary><strong>数据工程、预测和实时处理实验</strong></summary>

- 在 Ubuntu 单节点用 Hive、Spark 和 DataX 对照查询结果，补入迟到的数据，再看哪些指标发生了变化。10 倍和 100 倍数据量的实验选了部分核心指标。
- 预测实验按时间顺序滚动验证，用模拟数据比较季节基线、树模型和深度学习模型。
- Kafka 和 Flink 的单机实验覆盖时间窗口和故障恢复。CDC 实验还检验了源记录删除后，Hive 侧的数据能否跟着更新。
- [各项实验的环境、结果和后续计划](docs/项目交付与剩余事项.md)

</details>

## 文档导航

| 了解设计 | 查看实验 | 学习与复现 |
|---|---|---|
| [系统设计](docs/系统设计文档.md) | [阶段一 · 分层数仓](docs/阶段一_分层数仓与分布式计算.md) | [完整运行说明](docs/项目完整说明.md) |
| [指标字典](docs/指标字典.md) | [阶段二 · 预测与归因](docs/阶段二_预测与智能归因.md) | [学习计划](docs/两个月项目学习计划.md) |
| [工程复盘](docs/问题发现与工程复盘.md) | [阶段三 · 实时管道](docs/阶段三_数据质量与实时管道.md) | [阶段四 · 服务化交付](docs/阶段四_服务化与可视化交付.md) |
| [交付边界](docs/项目交付与剩余事项.md) | [阶段五 · 能效情景](docs/阶段五_能效基线与节能情景.md) | [真实数据展示页](docs/phase5.html) |

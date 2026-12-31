<p align="center"><img src="docs/assets/energytrace-banner.svg" width="100%" alt="能迹 EnergyTrace——工业能源智能决策平台。模拟工厂 W05 车间 11 月能耗环比上升 29.44%。" /></p>

<p align="center">
  <a href="https://yzc0219.github.io/industrial_energy_analysis/opsd/"><strong>真实购电 ↗</strong></a> ·
  <a href="https://yzc0219.github.io/industrial_energy_analysis/">模拟报告 ↗</a> ·
  <a href="#本地试用">本地试用</a> ·
  <a href="README.en.md"><strong>English</strong></a>
</p>

**能迹 EnergyTrace——工业能源智能决策平台**

工厂今天少买了电，哪些时段降得最多？是设备少用了电，还是光伏多发了电？能迹把预测、购电曲线和分表读数放在一起，方便逐项核对。选一块真实电表，试算换时段能省多少钱。在本地把方案派给负责人，记下执行过程，再用一周或更长时间的读数核对效果。

## 选一组数据试试

| 数据 | 可以核对什么 |
|---|---|
| [模拟工厂 P01](https://yzc0219.github.io/industrial_energy_analysis/) | 从车间能耗变化追到产量和单耗，在本地工作台试跑整改与复核。 |
| [德国工业电表](https://yzc0219.github.io/industrial_energy_analysis/plants/OPSD_DE.html) · [自动选模](https://yzc0219.github.io/industrial_energy_analysis/plants/OPSD_DE-auto.html) | 对同一批购电读数，四周中位数标记了 107 个待查日，逐周选模标记了 98 个。进入[小时回放](https://yzc0219.github.io/industrial_energy_analysis/opsd/)查看分表证据。 |
| [韩国钢厂](https://yzc0219.github.io/industrial_energy_analysis/plants/REAL_STEEL_KR.html) | 从每天 96 个采样点看用电、峰值负荷与气温的关系。 |
| [爱尔兰制造厂](https://yzc0219.github.io/industrial_energy_analysis/plants/REAL_FACTORY_25.html) | 对照四组车间和 43 块表计，分清零用电和没有有效读数的日期。 |
| [欧洲蒸汽研究样本](https://yzc0219.github.io/industrial_energy_analysis/plants/REAL_HYBRID_24.html) | 结合逐时蒸汽需求和电价，估算电锅炉成本。数据来自公开研究的模型输入。 |

在线报告右上角可以切换样本。费用按各组数据的参考价估算。[数据来源、采样规则和复现方法](data/real_diagnostics/README.md)

## 同一天的电，换个时间买能省多少？

[在工厂 3 试算 2016 年 11 月 29 日](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&mode=auto&view=shift)。按当周模型预测，全天要购电 1,997.722 kWh。假设每小时能调整 10%，且只能在同一个 6 小时段内挪动，预计能转移 **75.377 kWh**，电费从 **2,228.03 元降到 2,222.20 元**。这 5.83 元来自时段价差，全天购电量没有减少。

拿当天的实测读数复核，常规方案有 21 个小时需要调整。改用[留余量方案](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&mode=auto&view=shift&scenario=reserve)，预计少付 3.28 元，需复核的时段降到 11 个。这里用德国电表和奥地利日前参考价做历史试算。可以在本地填入自己的 24 个电价和可停负荷，再看少买多少电。[计算方法与复核结果](docs/opsd-shift.md)

## 预计省得多，就该先做吗？

[把这一天的五个方案放在一起看](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-11-29&mode=auto&view=shift&priority=1)。20% 移峰每次预计能省 **9.88 元**。把方案套到前四个周二的读数上，96 个小时里有 **63 个**需要复核。10% 留余量每次只省 **3.28 元**，需复核的降到 **8 个**。

假设一次投入 6 元，每次执行花 0.50 元，按相同条件执行 12 次。若最多接受 24 个复核小时、要求 6 次内回本，工作台建议先看 **10% 留余量**，预计第 3 次回本，12 次净收益 **27.36 元**。这些成本是演示假设。在本地可以[逐案填成本、改复核上限，再看排序](docs/opsd-priorities.md)。

**一个班组能不能接着做两家工厂？** 在本地「整改台账 → 跨厂投资组合优化」里，用德国三厂 `2016-11-29` 的冻结预测试一遍。预算 15 元、1 人、14 天，同时开工只能选工厂 3，预计净收益 27.36 元。切换到错峰开工，同一人可以各做 7 天，预计净收益合计 **37.80 元**。工作台会列出每天的用人、投入、复核风险和落选原因。也可以导入自己的项目，或试试内置的 10 万元预算样例。[查看排期、审批与下发示例](docs/opsd-portfolio-optimization.md)

**批完以后人手变了怎么办？** 还是这两家工厂。按 2 人同时施工批准后，如果到了第 2 天两厂都还没开工，现场只剩 1 人，14 天内就只能先做三厂，预计净收益降到 27.36 元。第 3 天补回人手，两项又都能排下。打开「执行偏差与重排」，还可以按工厂延期或同方案核验结果重新估算。每次调整都能对照原审批。[跟着样例试一次](docs/opsd-portfolio-replanning.md)

## 预计省 5.83 元，后来省到了吗？

公开电表显示，工厂 3 在 11 月 29 日比上一周同一天多购了 **424 kWh**。两天按同一套电价算，多付了 **486.16 元**。这些读数没有对应的执行记录，所以这笔差额只放在历史对比里，实际收益留空。

如果把观察时间拉到一周呢？打开[工厂 3 的 7 天对比](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-03-12&view=shift)，展开「多日核验演练」。这一周比通常少买了 **259.5 kWh**。把机器开工强度和气温算进去，差额变成 **562.192437 kWh**。[查看这两个数怎么算](docs/opsd-periods.md)。

有现场工单时，可以[把方案派给负责人](docs/opsd-actions.md)，上传整改前后的电表、产量和气温记录。工作台把电价、产量和天气的影响分开，按 **7、14 或 28 天**核验。点「整改台账 → 跨厂收益汇总」，按实测日期查看三家工厂的净收益。预计金额单列，历史演练不入账。

## 一天比预测少买了 1,514.810 kWh，先看哪儿？

[打开工厂 3 的 2016 年 12 月 28 日](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-12-28)。上个周日，工作台拿 **64 个可比日**检查了四种模型，岭回归的平均误差最小。这天它预测购电 2,318.060 kWh，电表实际记录了 803.250 kWh。

和上周三逐小时对照，降幅最集中的时段是 **07:00–10:00 UTC**。这三小时里，电网购电从 511.250 降到 101.250 kWh，通风用电也从 131.000 降到 25.250 kWh。两块表连续三个小时都比上周低，值得先查通风启停记录和当班安排。仅凭电表还无法判定设备故障。

[![能迹工作台展示工厂 3 的预测、购电变化和通风分表读数](docs/assets/energytrace-opsd.png)](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-12-28)

## 一家工厂适用的模型，换一家还准吗？

每周日，系统只用当时已有的记录，为每家工厂选择下周的模型。四个候选是上周同期、四周中位数、四周加权和岭回归。下表在各厂相同的一组日期上比较日购电量的平均绝对误差（MAE），单位是 kWh，越低越好。

| 工厂 | 可比日 | 固定四周中位数 | 按周选模 | 回看误差最小的固定模型 |
|---|---:|---:|---:|---|
| [工厂 1](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial1) | 418 | 95.628 | 88.328 | 四周加权 |
| [工厂 2](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial2&date=2017-02-07) | 379 | 9.502 | 9.560 | 四周加权 |
| [工厂 3](https://yzc0219.github.io/industrial_energy_analysis/opsd/?site=industrial3&date=2016-12-28) | 358 | 298.068 | 291.177 | 岭回归 |

工厂 1 和 3 的误差分别下降 7.63% 和 2.31%。工厂 2 的误差反而增加了 0.62%。点击「查看依据」可以查每周的选模记录，也可以切回「四周基准」复查原来的 107 个待查日。

自动选模下有 **98 个待查日**。其中 47 个能找到变化相符的分表。其余日期会说明能定位到哪个时段、哪天有插补，或为什么该先查预测依据。

数据来自 [Open Power System Data · Household Data 2020-04-15](https://data.open-power-system-data.org/household_data/2020-04-15/)。[查看回测和归因方法](docs/opsd-models.md) · [核对原四周基准](docs/opsd-meter-replay.md)

## 模拟工厂的能耗涨了 29.44%，全因增产吗？

2025 年 11 月，表面处理车间（W05）比上个月多用了 **41.92 吨标准煤（tce）**。生产记录显示，10 月停产了 8 天，11 月一天也没停。车间处理的面积从约 14.88 万平方米增至 17.97 万平方米。

如果每平方米的能耗跟 10 月一样，多处理的这部分面积就需要多用 **29.51 tce**。剩下的 **12.41 tce** 来自每平方米能耗的上升。要排查浪费，我会先从这部分查起。

[![决策工作台截图。W05 月能耗从 142.376 增至 184.296 tce，右侧分别列出产量和单耗变化的影响。](docs/assets/energytrace-decisions.png)](docs/工业能源智能决策平台.md)

查完这条预警，还可以在工作台里试试下面三步。

- **看下周用量。** 打开「7 日预测」，对照上周预测和实际用量差了多少，再看下周的能耗和费用。
- **换个时段算电费。** 在「移峰试算」里载入示例电价和负荷。每天产量和用电量都一样，调整开工时段后，电费从 3,610 元降到 2,750 元。省下的 860 元来自电价差。在「设备排程」页签还可进一步叠加开机最低产量（`min_rate`）、最短停机（`min_down`）和检修窗口（`maintenance_hours`）做单日 MILP 约束试算。
- **回头看整改效果。** 建一张任务，记下负责人、措施和实施日期。按示例走完，系统会对照基准期和实施后各 28 天的数据。把产量差异算进去，节能量是 **−21.714601 tce**。这次复核发现，每平方米的能耗反而更高了。

## 本地试用

准备好 Python 3.12 或 3.13。仓库自带演示数据，启动演示无需 MySQL，也不用另下原始大文件。

```bash
git clone --depth 1 https://github.com/YZC0219/industrial_energy_analysis.git energytrace-demo
cd energytrace-demo
python -m pip install -e ".[extensions]"
python -m apps.platform --demo --open
```

Windows 装好依赖后也可以双击 [start_decisions.cmd](start_decisions.cmd)。一个服务里有三个常用入口。

- [决策工作台](http://127.0.0.1:8020/decisions)可以试跑模拟工厂的任务流程，也可以[对德国电表自定义电价与移峰条件](http://127.0.0.1:8020/decisions?source=opsd&site=industrial3&date=2016-11-29&view=shift)。
- [多厂工作台](http://127.0.0.1:8020/opsd/)可以切换工厂，查看异常证据、体检报告和数据大屏。
- [应用导航](http://127.0.0.1:8020/applications)汇总所有入口，包括运行看板、数据探索、[基础 API](http://127.0.0.1:8020/docs)和[决策 API](http://127.0.0.1:8020/decisions/docs)。

默认端口是 `8020`。如果端口已占用，在命令后加 `--port 8021`，再使用对应的端口打开页面。

在决策工作台的「模拟工厂」里选「表面处理车间 · 2025-11」。想试试从新建任务到复核的全过程，可以照着[操作示例](docs/工业能源智能决策平台.md)走一遍。任务保存在本机，关掉页面后还能接着看。

## 全栈能力与容器化部署

在原有单进程演示工作台之外，仓库补充了独立前后端、认证、不确定性压测、企业数据碳排闭环与生产部署栈，均保持对既有 `/decisions` 页面与冻结 v1 API（33 条路径）的兼容：

- **React 19 + TypeScript 6 页签投资组合工作台（`/studio`）**：位于 `apps/web/portfolio-studio/`，Access Token 仅驻留运行内存，覆盖 6 个完整业务页签：
  1. **跨厂投资组合优化（0-1 MILP）**：预算有效前沿交互图、CSV 批量导入、SHA-256 立项审批与原子下发；
  2. **执行偏差与重排**：人手/延期/核验触发动态重排与版本对照；
  3. **设备级 MILP 排程**：24 小时启停、最低负荷、最短停机与检修窗口约束；
  4. **跨厂 M&V 实测汇总**：分厂核验与锁定预计 / 历史演练 / 现场实测严格分口径；
  5. **收益不确定性压测**：接入 `intelligence/optimization/portfolio_uncertainty.py`，以固定种子确定性执行蒙特卡洛模拟，输出 P05–P95 分位、CVaR90、盈亏平衡电价冲击、方差归因与电价 × 预测二维压力矩阵（标明 `is_simulation: true`）；
  6. **企业数据、碳核算与移峰闭环**：企业电表增量接入、5 维质量监控与隔离区（`pipelines/ingestion/enterprise_ingest.py`）、区域电网 Scope 2 碳核算（`domain/carbon/emissions.py`，严格区分位置法直接减排与峰谷边际估算），以及 24h 移峰仿真直连投资组合 MILP 与不确定性压测，详见[企业遥测、碳核算与组合闭环文档](docs/enterprise-closed-loop.md)。
- **Node.js + SSE + React 多 Agent 协作台（`apps/agent-workbench/`）**：提供标准 `GET /api/events` 实时流推送（32 连接上限、心跳清理、双密钥脱敏与优雅关闭），配套 React 19 + TypeScript + Tailwind 前端并保留 `/legacy` 原版回退。
- **HS256 JWT 认证与原子刷新轮换（`ENERGY_AUTH_MODE=jwt`）**：纯标准库实现 HS256 签名与 PBKDF2-SHA256 口令哈希，支持 HttpOnly `SameSite=Lax` Refresh Cookie 原子轮换（内存锁或 Redis `SET NX EX`）、工厂级 RBAC 隔离与权限实时重载，完整保留既有 `disabled` / `token` 模式。
- **生产加固与 Docker Compose + Nginx 部署栈（`infrastructure/docker/fullstack/`）**：提供免鉴权就绪探针 `GET /api/v2/decisions/ops/health`、受鉴权保护的 Prometheus 指标 `GET /api/v2/decisions/ops/metrics`（含 `energytrace_enterprise_plants_total` 与 `energytrace_enterprise_telemetry_rows_total`）、严格查询参数边界校验，以及非 root FastAPI 容器 + 多阶段构建 Nginx 前端；审批账本与企业遥测库（`ENERGY_ENTERPRISE_DB`）均持久化在 `decisions_data` 卷中，MySQL / Redis / FastAPI 隔离在内网。

可运行 `python -m tools.verify_fullstack_e2e --skip-npm` 执行一键全栈体检（Compose/CI YAML 校验、Node 回归与 JWT / 可观测性 / 组合下发与重排 / 不确定性 / 企业遥测与碳核算回归），完整构建与容器部署步骤见[全栈部署指南](docs/fullstack-deployment.md)。

## 模拟工厂报告里有什么

报告覆盖 **8 个车间、6 种能源、731 天**。下表汇总了模拟工厂 2024 至 2025 年的用能情况，复现时使用随机种子 `20240918`。

| 综合能耗 | 能源费用 | 碳排放 |
|---:|---:|---:|
| **63,759.63 tce** | **约 2.15 亿元** | **156,783.46 tCO₂** |

从停产日看，4 个间歇生产车间在 58 个停产日里仍花了约 **79.39 万元**。从全年看，按 2024 年的单耗和 2025 年的产量估算，2025 年节能量约 **731 tce**，对应约 **247 万元**毛收益，尚未扣除改造投入。

[查看各项指标怎么算](docs/指标字典.md) · [打开在线报告](https://yzc0219.github.io/industrial_energy_analysis/)

## 从清洗数据到跟踪整改

最初，我用 Python 清洗原始记录，装入 MySQL，再用 29 组 SQL 回答各车间用了多少能源、花了多少钱。做完报告后，我想继续追问，看到一条预警，下一步能做什么？

现在这些功能共用一个 Python 应用。[数据管道](pipelines/)处理原始记录，[业务模块](domain/)定义车间、计量和整改逻辑，[指标与语义层](governance/)统一报表和接口的计算口径。[预测、归因与排程](intelligence/)和[数据库及部署配置](infrastructure/)各有自己的目录。旧命令仍能启动同一套实现。

| 想知道什么 | 从哪里读起 |
|---|---|
| 一条记录怎么变成报表上的数字？ | [清洗](pipelines/cleaning/clean_data.py) → [装载](pipelines/warehouse/import_mysql.py) → [SQL 分析](infrastructure/mysql) → [指标定义](governance/) |
| 切换年份和车间，报告跟着怎么变？ | [分析周期](domain/energy/analysis_context.py) → [报告读取、组装与渲染](apps/report) |
| 每周怎么选模型，分表怎么核对？ | [分钟对账](tools/opsd_meter_audit.py) → [逐周回测](domain/energy/meter_forecast.py) → [核对分表](domain/energy/meter_attribution.py) → [工作台](apps/web/decision_ui/electricity.js) |
| 移峰方案为什么这样排？ | [生成候选方案](apps/opsd_priorities.py) → [核对历史限制、计算净收益和回收期](intelligence/optimization/plan_priority.py) → [独立复算](tools/audit_opsd_priorities.py) |
| 怎么区分预计、历史对比和实际收益？ | [电表任务](apps/opsd_tasks.py) → [单日](domain/energy/grid_review.py) / [多日校正](domain/energy/grid_window.py) → [跨厂汇总](apps/opsd_portfolio.py) |
| 企业电表如何闭环到碳核算、移峰与投资压测？ | [增量入库与 5 维质量](pipelines/ingestion/enterprise_ingest.py) → [Scope 2 碳核算](domain/carbon/emissions.py) → [24h 分析与桥接](apps/enterprise_analytics.py) → [不确定性压测](intelligence/optimization/portfolio_uncertainty.py) |
| 一条预警怎么变成整改记录？ | [工作台入口](apps/platform.py) → [用能分析](domain/energy/decision_analysis.py) → [任务与复核](domain/energy/remediation.py) |

原来的 `python src/make_report.py` 和 `src.api:app` 仍可用。要扩展功能，请从 [apps/report](apps/report/) 和 [API 路由](apps/api/routers/) 开始。

## 用 PySpark 处理 1.057 GB 公开数据

工作台以三块购电总表做预测，另查 24 块分表。下面的压测覆盖更多测点，统计范围更大。

这次用的是 Open Power System Data（OPSD）公开的电表和电网记录。我用 PySpark 3.5.1 在本机（`local[8]`）完成清洗和汇总，耗时 **56.78 秒**，平均 **19.05 MB/s**。

其中，分钟级电表文件从 **850.7 MB** 的 CSV 转成 **100.89 MB** 的 Parquet，压缩比 **8.43 倍**。展开 24 块电表后，55,371,192 个观测单元里有 35,504,339 个空值。按分钟查出 3 次 `EXTREME_SPIKE`，按日汇总后标出 35 个 2σ 异常日。

[复现实验](experiments/bigdata_benchmark/README.md) · [查看原始运行记录](experiments/bigdata_benchmark/output/bigdata_run_report.json) · [查看 HTML 报告文件](experiments/bigdata_benchmark/output/bigdata_report.html)

## 两次让我改了代码的排查

**清洗完，为什么预警反而多了？** 一条记录里只有一个读数异常，我却把整行删了，导致按车间和日期汇总时，有 34 组记录少了一种能源。后来只把有问题的值置空，再按车间、能源和月份补齐。再跑一遍，缺少能源品种的记录从 34 组降到了 0 组。

**新数据已经入库，为什么报告没变？** 我从报表往回查，发现日期维表还停在旧日期。视图做 `INNER JOIN` 时，新记录全被过滤了。现在清洗时会按数据范围扩展日期维表，装载时再检查一次。

[看完整排查过程和回归测试](docs/问题发现与工程复盘.md)

## 从头生成模拟工厂报告

如果你想从头生成在线报告，用 `main` 分支，在项目根目录准备好 Python 3.12 和 MySQL 8.0+。先[设置数据库连接](docs/项目完整说明.md)，脚本会读取 `MYSQL_USER` 和 `MYSQL_PWD`。

首次运行请用空的练习库。`--init --full` 会重建表，后续增量更新只需运行 `python -m pipelines.warehouse.import_mysql`。

```bash
python -m pip install -e ".[extensions]"
python -m pipelines.ingestion.generate_data
python -m pipelines.cleaning.clean_data
python -m pipelines.warehouse.import_mysql --init --full --run-analysis
python -m apps.report.cli
```

### 单独启动报告和基础 API

```powershell
.\start_viz.cmd
```

也可以运行 `python -m uvicorn src.api:app --host 127.0.0.1 --port 8010`。启动后打开 <http://127.0.0.1:8010/>，入口页列出报告、数据大屏、操作台、运行看板、数据探索；各页面顶栏也能互相跳转。

| 地址 | 内容 |
|---|---|
| `/` | 可视化入口（数据源 / 报告 / 模型状态一览） |
| `/report` | 分析报告；页内可切「数据大屏」「操作台」 |
| `/diagnostics` | 诊断工作台：异常筛选、证据问答、人工处置 |
| `/pipeline` | 管道运行看板：批次步骤、启动延迟、逐字段对账 |
| `/data-explorer` | 导入 JSON / XML / CSV 自动出图，可存回 MySQL |

报告也直接放在了 `output/report.html`，可以离线打开。需要问答和反馈时，通过本机服务的 `/report?view=ops` 进入操作台。

<details>
<summary><strong>单独运行各部分</strong></summary>

诊断工作台与运行看板都挂在同一个服务上，`start_viz.cmd` 会一并带起。若需要后台持续采集管道状态，可另开进程运行 `python -m tools.collect_pipeline_status --interval 60`；不运行也可以——看板打开时会自行按需采集。历史与过期记录会明确标注，详见[运行看板说明](docs/数据管道运行看板.md)。

演示使用本地证据检索。默认单机模式关闭鉴权，多厂 API 可按[访问策略](apps/api/auth.py)配置令牌。GitHub Pages 托管静态报告和回放，问答与反馈在本机服务中运行。详见[工作台说明](docs/智能诊断工作台.md)。
</details>

<details>
<summary><strong>Docker / Airflow · 调度与结果检查</strong></summary>

```powershell
docker compose -f infrastructure/docker/docker-compose.yml up -d --build
```

访问 <http://localhost:8080>，在 Airflow 中触发 `energy_pipeline`。Docker 数据位置按本机环境配置。详见[Windows 运行手册](docs/Windows_Docker_故障排查与答辩演示.md)。

```powershell
python -m pytest -q --basetemp tmp/pytest
# MySQL 已启动时，显式运行数据库测试
$env:MYSQL_PORT = "3307"
python -m pytest -m db -q --basetemp tmp/pytest_db
# 已生成报告时核验前端聚合
node tools/verify_filter.mjs
```

默认测试跳过 MySQL `db` 测试。项目保留了 29 组 SQL 的查询快照，方便改完代码后逐项对照。[查看流程](docs/测试文档.md)。

</details>

## 继续探索

| 想试什么 | 代码与说明 |
|---|---|
| 换一种方法清洗相同的 CSV | [DuckDB、Spark SQL 与 Flink SQL 对照](infrastructure/mysql/declarative/README.md) |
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
| [全栈部署指南](docs/fullstack-deployment.md) | [跨厂投资组合优化](docs/opsd-portfolio-optimization.md) | [全栈体检脚本](tools/verify_fullstack_e2e.py) |

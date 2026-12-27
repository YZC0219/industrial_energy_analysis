# CDC 业务数仓入口与验收

## 本次交付

2026-09-30 已使用真实 MySQL、Debezium 和 Kafka 验证业务结构的物理删除，
并复用项目原有 `10_dwd_energy.sql`、`20_dws.sql`、`30_ads.sql` 核验指标传播。
SQL 文件没有修改；实跑只将库名映射到新建的隔离数据库，DWD 的输入替换为
经过版本归并的 CDC 当前快照。原有 MySQL 装载、DataX 和 `energy_pipeline` 不受影响。

| 阶段 | DWD 有效行数 | DWS 日费用 | DWS 月费用 | ADS 全厂日费用 |
| --- | ---: | ---: | ---: | ---: |
| 真实插入两条业务事实 | 2 | 30.00 | 30.00 | 30.00 |
| 真实修正一条事实 | 2 | 37.00 | 37.00 | 37.00 |
| 真实物理删除该事实 | 1 | 20.00 | 20.00 | 20.00 |
| 向隔离 Kafka 主题末尾追加原来的旧插入事件并完整重放 | 1 | 20.00 | 20.00 | 20.00 |

证据：[源端与快照清单](../experiments/evidence/phase1/cdc/mysql_cdc_business_source_20260930203846.json)、
[DWD/DWS/ADS 验收报告](../experiments/evidence/phase1/cdc/mysql_cdc_business_warehouse_20260930203846.json)。
快照保留真实的完整 CDC envelope、删除前镜像、binlog 位点和 Kafka offset。
维表和产量是隔离测试夹具，源事实也是专门插入的业务样本；这些结果证明真实
删除机制和项目 SQL 的传播能力，不代表采集了某家企业的真实生产事实。

故障注入在 DWD 已写入、DWS/ADS 尚未更新时主动中断：提交水位线没有前进，
新快照的执行意图阻止旧快照回退；随后重跑新快照成功修复全部汇总。
旧的插入快照在正常完成后也被拒绝。

## 入口与版本规则

- `tools/export_mysql_cdc_batch.py` 冻结单分区主题的 end offset，只接收从 offset 0
  开始、无缺口的完整历史，生成独立的 `schema_version=2` 快照文件。
- **按 binlog 文件序号、position、row 判定业务版本**；Kafka offset 仅用于冻结
  读取边界与恢复进度。连接器重复发出的旧消息即使有更大的 Kafka offset，也不会
  覆盖更新的删除。删除保留旧 `updated_at`，不伪造修改时间。
- 业务键改变时同时保留旧键的删除版本和新键的当前版本。源主键、完整行镜像、
  数值、日期、业务键、source identity 和 binlog lineage 都会检查。
- `spark/apply_mysql_cdc_batch.py` 重建并验证原始事件所对应的快照，检查维表匹配，
  然后执行原有 DWD/DWS/ADS SQL，并核对业务键、删除状态和三层费用守恒。
- `cdc_snapshot_intent` 在写入 DWD 前记录目标边界；`cdc_snapshot_watermark` 在
  所有层与质量检查通过后记录提交边界。主题切换、边界回退、同边界内容冲突均阻断。
- 新入口采用**完整当前快照模式**，保留所有已知业务键的删除版本。首次接入时，
  快照若遗漏已有 DWD 键会停止，防止不完整引导静默覆盖仓库。

该 v2 文件不发布到现有 v1 `energy-events`，不直接用于既有 Flink 窗口或
`updated_at` 对账器。完整历史保存在内存并逐次重放，适合当前项目规模；大规模
常驻消费、事务性多表提交、跨分区排序、topic 重建恢复、DDL 演进与 HA 尚未覆盖。

## 手工运行

连接器必须从创建起使用 `snapshot.mode=initial`，且只捕获目标事实表；
`decimal.handling.mode=string`、`time.precision.mode=connect` 已加入注册配置。
主题必须单分区、保留完整历史。首次快照尚未结束、历史过期或被压缩出缺口时，
入口会停止。维表与产量需先同步为 ODS 的 `current` 快照。

```powershell
python -m tools.export_mysql_cdc_batch --connector energy-mysql-cdc --topic energy-cdc.industrial_energy.fact_energy_consumption --output output/mysql_cdc_snapshot_YYYYMMDDHHMMSS.json
```

在具备同版本项目文件、Spark 与 Hive catalog 的 Linux 环境执行：

```bash
PYSPARK_PYTHON=/path/to/python3.11 PYSPARK_DRIVER_PYTHON=/path/to/python3.11 \
  spark-submit --master 'local[2]' spark/apply_mysql_cdc_batch.py \
  --database energy --biz-date YYYY-MM-DD \
  --snapshot output/mysql_cdc_snapshot_YYYYMMDDHHMMSS.json \
  --output output/mysql_cdc_business_YYYYMMDDHHMMSS.json
```

`--database energy` 使用主业务库。上述命令是部署入口，**本次没有向主业务库执行**。
验证工具 `tools.verify_cdc_business_runtime` 只创建新的源端测试库、主题和独立 VM
工作目录，不覆盖现有 VM checkout；新文件和下载包在本地 D 盘，VM 数据位于
已有 D 盘虚拟磁盘。

## 调度入口

新增 `energy_cdc_warehouse` DAG，默认暂停、无自动计划、单次运行并发为 1：

```text
sync_current_dimensions → capture_complete_cdc → apply_cdc_dwd_dws_ads
```

部署环境使用可选 `docker-compose.cdc-warehouse.yml` 传入：

| 变量 | 用途 |
| --- | --- |
| `CDC_WAREHOUSE_ENABLED=1` | 启用新 DAG 的执行入口 |
| `CDC_EXCLUSIVE_SOURCE_CONFIRMED=1` | 部署方确认已停止旧 DataX 能耗写入及模拟源再装载 |
| `CDC_CONNECTOR` / `CDC_SOURCE_TOPIC` | 完整主业务事实的初始快照连接器及主题 |
| `CDC_PYSPARK_PYTHON` | Linux 上适配 Spark 的 Python 路径 |
| `CDC_BOOTSTRAP` / `CDC_CONNECT_URL` | Airflow worker 可访问的 Kafka 与 Connect |

默认前两个开关均为 0。SSH 模式还需现有 `docker-compose.lakehouse.yml` 的
连接配置、私钥及 pinned known_hosts。`run_remote_lakehouse --input` 仅允许
项目 `output/mysql_cdc_snapshot_*.json`；在写入前核对 VM 的 Git SHA，上传后
校验 SHA256，拒绝覆盖内容不同的已有文件。

2026-10-01 已完成该 DAG 的真实调度端到端验证：独立 Airflow 元数据库与
LocalExecutor 调度器运行同一 DAG 文件，维表经真实 MySQL → DataX → HDFS 同步，
再捕获 CDC 并通过 SSH 执行原 DWD/DWS/ADS SQL。新建源库在连接器注册前已有两条
记录，初始快照实际产生两条 `op=r`；首次三个任务全部成功，金额均为 30.00。
随后真实物理删除 id=1，第二次三个任务全部成功，有效行数由 2 降为 1，
日汇总、月汇总和 ADS 金额均降为 20.00，DWD 保留删除标记。

[调度证据](../experiments/evidence/phase1/cdc/mysql_cdc_business_scheduler_20261001204940.json)固定运行代码的
Git SHA；[归档审计](../experiments/evidence/phase1/cdc/mysql_cdc_business_scheduler_audit_20261001204940.json)
验证两批快照完整重放、数仓输入 SHA256，以及删除后的全部源字段对账。
独立调度初始阶段检查了实际快照事件及预设指标。
测试仅使用独立测试库、HDFS 路径、VM checkout 和调度实例；验证结束停止测试调度器
并暂停测试连接器。**主库写入切换仍未执行**。
不得让新 DAG 和原 DataX 能耗写入同时运行。
数仓多表写入不是跨表事务，运行失败时可能出现暂时不一致；执行意图与成功后才
推进的提交水位线用于阻止回退并允许重跑，消费方仍应遵循成功发布门禁。

[Airflow 状态报告](../experiments/evidence/phase1/cdc/mysql_cdc_business_dag_import_20260930.json)记录实际
metadata database 中的暂停状态。另使用现有 Airflow 镜像的 Paramiko，对
独立 VM Git checkout 实测 SHA 固定、快照上传、相同文件重复上传及内容冲突拒绝；
[SSH 输入报告](../experiments/evidence/phase1/cdc/mysql_cdc_business_ssh_input_20260930.json)保留测试的 Git SHA
与源快照 SHA256。这是输入传输验证，没有执行生产 DAG 或改动原 VM checkout。

复现实验使用 `python -m tools.verify_cdc_scheduler_runtime`；每次新建带时间戳的
隔离资源，并拒绝复用已有目标。`CDC_DAG_ID` 与 `CDC_TARGET_DATABASE` 仅允许
默认主流程名称或规定格式的独立测试名称，源库与目标 HDFS 路径必须对应。

## 主业务源全量初始快照对账（2026-10-01）

当前 Docker MySQL 的 `industrial_energy.fact_energy_consumption` 已有 20,704 条
记录。新增独立只读连接器，在不修改业务记录、不启动主数仓写入的情况下，捕获
全部 20,704 条 `op=r` 初始快照；按源主键逐条比较全部 14 个字段，读取前后源数据
相同且快照全部匹配。[对账报告](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_reconciliation_20261001225051.json)
与[压缩原始快照（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_main_raw_20261001225051.json.gz`）保留行数、
内容摘要和完整事件。读取不加锁，结论仅适用于本次前后数据相同的窗口；这批数据
来自项目现有业务表，本验证不证明它是外部工业现场数据。

**源端对账通过，数仓切换门禁未通过。** 20,704 条记录对应 19,006 个业务键，
有 1,698 个键包含多个源 ID。当前 CDC 数仓按日期、车间、能源类型识别唯一业务行，
对此初始快照返回 `Conflicting images at the same binlog version`，拒绝产生歧义
数仓输入。本次没有删除、合并或覆盖这些记录；应先明确这些行代表历史版本还是
多笔可累加事实，再决定主键与版本策略。此前隔离删除验证仍然有效，但不能据此
宣称主业务源已完成切换。连接器在验证结束后已暂停。

只读对账复现入口为 `python -m tools.verify_main_cdc_snapshot`。

## 重复记录诊断与导入修复（2026-10-02）

进一步比较发现，上述 1,698 组均为两条记录，除 `id` 外全部字段完全相同，
没有新版本或额外可累加事实的证据。项目 DDL 明确要求日期、车间、能源类型唯一。
导入器原先在装载时设置 `UNIQUE_CHECKS=0`；现已改为保持唯一性检查，防止重放
绕过目标业务键约束。此风险与现象一致，但仅凭当前数据无法证明历史重复的具体
产生过程。

[真实导入重放报告](../experiments/evidence/phase1/cdc/mysql_cdc_business_import_replay_20261002002734.json)
使用新建测试库运行项目真实 `load_csv`：两次普通 LOAD DATA、两次 upsert，行数
始终为 2，业务键数同样为 2；6 项装载辅助测试通过。原业务记录未变动。

[待审批清理计划](../experiments/evidence/phase1/cdc/mysql_cdc_business_duplicate_plan_20261002002842.json)
列出每组保留 ID 和冗余 ID，拟保留最小 ID，仅处理其余字段完全一致的记录。
计划包含源内容摘要，并要求执行前复核、检查引用、暂停写入、完整备份和事务验收。
本计划尚未执行，主库切换仍被重复业务键门禁阻止。

### 已授权清理与复验

上述计划随后获用户“继续”授权，2026-10-02 已执行。
[清理报告](../experiments/evidence/phase1/cdc/mysql_cdc_business_duplicate_repair_20261002011951.json)记录：
先暂停主写入 DAG 并确认没有运行或排队批次，检查不存在入站外键与源表触发器，
锁住源记录并复核完整源内容摘要；在独立备份库保存全部 20,704 条原始记录，
同时生成[压缩备份（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_repair_backup_20261002011951.json.gz`）。
仅删除计划列出的 1,698 条完全重复记录，保留每组较小 ID。

事务内验证剩余记录与业务键均为 19,006，金额与每键保留一条的原记录集合一致；
提交后再次逐字段核对，保留记录未发生其他改变，完整备份与清理前源记录一致。
主写入 DAG 随后恢复清理前状态。完整备份库为
`industrial_energy_repair_backup_20261002011951`，并未删除。

[清理后主业务 CDC 对账](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_reconciliation_20261002012039.json)
捕获全部 19,006 条初始快照，全部 14 个字段匹配，读取前后数据相同，
`warehouse_projection_eligible=true`，重复业务键门禁已解除。
21 项相关测试通过。**这证明源数据满足当前 CDC 投影要求；主数仓写入切换仍未执行。**
切换需要停止旧能耗写入及模拟源再装载，部署同一代码版本到主 VM，并核对主库
维表、数仓及远程源连接；不能让两条写入链路同时运行。

### 主数仓切换准备已完成

[可审阅的切换方案](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_cutover_plan_20261002014412.json)
固定部署版本 `65f12d8`，在 D 盘建立独立 Airflow 代码、DAG 和日志目录，并在
VM 新建同版本 checkout；没有覆盖原 VM 代码。独立 scheduler 使用
`docker-compose.cdc-main.yml`，启用开关仍为 0，默认暂停、无自动计划。
源账号仅授予主源库 SELECT 权限，密码存于忽略的 D 盘部署环境文件。

准备阶段已确认主事实无维表/产量缺失，VM 可直接连接 Windows MySQL 的
`192.168.21.1:3307`，无须临时 SSH 隧道。新 Spark 配置显式连接原主
`metastore_db`，防止新 checkout 意外建立空的元数据库。
[固定版本 SSH 只读验收](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_catalog_20261002014412.json)
通过，实际查询主 DWD 为 19,006 行，表结构已有 `is_deleted`。

正式切换仍需确认：停用旧 `energy_pipeline` 日常模拟/导入链路，并在维护窗口
完整备份四层 HDFS 目录和 Derby 元数据库，之后启动独立 CDC 调度器执行首批主库
更新。切换后旧链路保持暂停，避免重新插入已删除的事实；发生失败则停止新写入，
从备份恢复后再决定恢复旧调度。准备阶段尚未暂停旧链路或写入主数仓。

## 主数仓已切换（2026-10-03）

经用户授权决定后执行，[主库切换报告](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_cutover_20261003002141.json)
记录首批三个任务全部成功。实际主库 `energy_dwd` 保留 19,006 条有效事实，
`energy_dws` 日/月汇总与 `energy_ads` 日汇总金额均为 **215,364,002.57 元**，
与源端一致；源记录未改动。成功提交的 CDC 水位线为本次主题 offset 19,006。
运行代码固定为 `65f12d8`，原分层 SQL 没有修改。

[归档审计](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_cutover_audit_20261003002141.json)
核验了全部源字段、完整事件重放、输入 SHA256 及 SQL 的 Git 内容摘要；
[压缩输入（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_main_input_20261003002141.json.gz`）可按审计记录
恢复成原始 JSON 文件。26 项相关测试通过。首批调度包含维表同步和全历史分区
更新，用时约 21 分钟，不能把该单节点全量更新模式描述为秒级流式数仓。

### 当前运行方式

- 旧 `energy_pipeline` **保持暂停**，避免模拟生成、再装载或 DataX 能耗写入覆盖 CDC 结果。
- 新 `cdc-main-scheduler` 使用独立元数据库 `airflow_cdc_main`，两个执行开关已启用。
- 源连接器持续运行；2026-10-03 已部署数仓 DAG **每日 02:00（Asia/Shanghai）**计划，自动批次的验收情况见下节。
- 已将本源主题设为 `cleanup.policy=delete`、`retention.ms=-1`、`retention.bytes=-1`，保留初始事件及删除历史供完整重放；[实际配置（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_main_topic_retention_20261003002141.log`）已归档。本实现不能直接清空或压缩为仅保留最新键的主题。
- 原 Airflow 页面连接旧元数据库，其同名 CDC DAG 仍是未启用的备用入口；新运行状态以独立元数据库和下述管理入口为准。
- 新代码通过显式 Spark 配置使用原主 Hive 元数据，原 VM checkout 没有被覆盖。

```powershell
python -m tools.main_cdc_operator status --deployment tmp/cdc_main_daily_20261003103045
python -m tools.main_cdc_operator trigger --deployment tmp/cdc_main_daily_20261003103045
```

触发入口会拒绝旧链路未暂停或当前 CDC 批次未完成的情况。运行凭据保留在该部署
目录的忽略环境文件中，未写入证据或 Git。不要同时恢复旧能耗写入链路。

### 保留的回退数据与启动恢复

四层 HDFS 完整备份位于 `/warehouse/energy_cdc_main_backup_20261003002141`，
HDFS 完整性检查为 HEALTHY，无损坏/缺失块；VM 元数据备份位于
`/home/yzc/industrial_energy_cdc_main_backup_20261003002141/metastore.tar.gz`，
并已另存[本地 D 盘副本（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_main_metastore_20261003002141.tar.gz`）。
原业务源的清理前备份也继续保留。备份未删除；本次成功切换没有执行回退。
[备份审计](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_backup_audit_20261003002141.json)
保留四层目录/文件数量、字节数及元数据副本 SHA256。

Docker 启动恢复入口已改为仅对子进程设置 `LOCALAPPDATA=D:\Docker\local-runtime`，
绕过旧残留套接字目录的访问问题。Windows 全局环境、原漫游配置和 D 盘 WSL 数据盘
没有调整；实际恢复后原 MySQL/Kafka/Connect/Airflow 服务与数据均存在。

## 每日自动更新（2026-10-03）

[当前部署记录](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_daily_deployment_20261003103045.json)
固定运行版本 `0918b63`，计划为 `0 2 * * *`，时区为 `Asia/Shanghai`。
`catchup=False`、`max_active_runs=1`，旧写入链路继续暂停。新部署位于 D 盘独立目录，
VM 使用 `/home/yzc/industrial_energy_cdc_daily_20261003103045/project`；主表、原元数据
和回退备份继续沿用。下一计划时间为 **2026-10-04 02:00（北京时间）**。

批次日期由 `logical_date` 转为北京时间后取日期；UTC 2026-10-01 18:00 对应
业务日期 2026-10-02。UTC 时间仍用于快照文件名，避免两个时间口径混淆。
部署前验证实际渲染后的远程命令。维表同步允许两次重试、间隔两分钟；
不可变快照捕获与数仓写入仍不自动重试，部分写入失败须核查水位线后恢复。

首个自动批次 `scheduled__2026-10-01T18:00:00+00:00` 曾遇运行环境中断与 SSH
banner 读取失败；恢复尝试又暴露日期模板经 shell 转义后的引号问题，已修复。
随后重跑原自动批次，没有补建历史批次。
[自动批次报告](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_daily_runtime_20261003105130.json)
确认三个任务全部成功，`run_type=scheduled`，业务日期为 2026-10-02，
恢复运行约 20 分钟。DWD 有效记录 **19,006 条**，DWS 日/月及 ADS 日汇总金额
均为 **215,364,002.57 元**；
[归档审计](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_cutover_audit_20261003105130.json)
确认完整事件重放、全部源字段一致、输入摘要及固定运行版本 SQL 摘要一致。
[压缩输入（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_main_input_20261003105130.json.gz`）
保留供复核，原始 JSON 留在 D 盘。该批次期间未主动改动源业务事实或删除回退备份。

Windows、Docker 和 Linux VM/HDFS 须在计划时刻运行且能互相连接。
本次恢复执行不能证明之前准点启动；`catchup=False` 也不保证补齐停机期间每一天。
管理入口的 `status` 可查看唯一写入状态、近期批次与下次北京时间计划。

### 启动后的一次运行检查

```powershell
python -m tools.main_cdc_health --deployment tmp/cdc_main_daily_20261003103045
```

该入口仅查询运行状态，不启动服务、不写入业务数据、不触发数仓任务。
每次结果保存到 D 盘 `output/mysql_cdc_main_health_<时间>.json`；全部检查通过返回 0，
任一失败返回 1。报告不包含密码、环境文件内容或连接器配置。
[2026-10-03 17:50 的实机记录](../experiments/evidence/phase1/cdc/mysql_cdc_main_health_20261003175021191374.json)
中五项全部通过，下一计划时间为 2026-10-04 02:00。

| 检查项 | 检查内容 | 失败后先处理 |
|---|---|---|
| `docker_services` | MySQL、Kafka、Connect、Postgres、主 CDC 调度器运行状态及已配置的健康检查 | 使用已有 Docker 启动恢复入口，确认相关容器启动 |
| `scheduler` | 旧写入暂停、新 DAG 启用、120 秒内调度心跳、最近批次状态与下次每日计划 | 查看独立调度器日志；失败批次按水位线及不可变快照规则核查后恢复 |
| `connector` | CDC 连接器及至少一个任务均为 RUNNING | 查看 Connect 日志及源 MySQL 连接状态，保留原主题历史 |
| `source_history_retention` | 本源主题禁用时间/容量过期且不启用压缩 | 核查主题配置；不要先清空主题或删除历史 |
| `vm_hdfs` | 已授权 SSH 可达、HDFS 安全模式关闭、主仓库目录可达 | 启动原 VM 和 HDFS，确认网络与数据节点恢复 |

这是检查时刻的可用性记录，不能代替源端逐字段/数仓金额对账，也不证明未来计划
一定准点运行。检查不自动修复或补跑；错误仅记录类型，详细原因在对应组件日志中查看。

### 2026-10-04 自动运行观察

[当日批次](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_daily_runtime_20261004153500.json)
计划在北京时间 02:00 启动，实际在 **15:09:39 启动、15:34:23 完成**，
延迟约 **13 小时 10 分钟**。首个维表同步任务遇 SSH banner 读取失败，
随后自动重试成功；本轮观察没有人工清理任务或手动触发。
三个任务全部成功，业务日期为 2026-10-03，19,006 条有效事实与源端一致，
DWS 日/月和 ADS 日汇总金额均为 215,364,002.57 元。
[输入与 SQL 审计](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_cutover_audit_20261004153500.json)
和[压缩快照（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_main_input_20261004153500.json.gz`）已归档。

[15:34 运行检查](../experiments/evidence/phase1/cdc/mysql_cdc_main_health_20261004153456316568.json)
五项通过，旧写入继续暂停，无活动批次，下一计划时间为 **2026-10-05 02:00**。
运行中的 `max_active_runs=1` DAG 可能暂不显示下一计划时间，检查现在允许此状态；
活动批次超过 45 分钟仍会报检查失败，避免无限等待被视为正常。

本次证明自动执行及维表重试恢复有效，**不证明准点运行或连续多天稳定性**。
计划时刻附近未查到该调度器日志，延迟的具体原因尚未确认；未据此改动 Windows
电源或系统设置。首次检查中的 `next_run_local=null` 误判记录仍保留为历史，
以修正后的检查逻辑和最终成功记录解释。

### 2026-10-05 自动运行观察

[当日归档](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_daily_runtime_20261005125000.json)
确认三个任务成功，业务日期为 2026-10-04；
[逐字段、输入与 SQL 审计](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_cutover_audit_20261005125000.json)
通过，19,006 条有效事实及三层金额 215,364,002.57 元保持一致。
[压缩快照（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_main_input_20261005125000.json.gz`）已留存。

计划时间为北京时间 02:00，DagRun 在 **03:07:19** 开始，首个维表尝试日志直到
**12:17:18** 才出现；该尝试遇 SSH banner 失败，第二次在 12:19 成功启动，
批次于 **12:39:18** 完成。归档增加任务级时间线和延迟字段；数据库中的任务开始时间
可能是最后一次重试，第一次尝试应结合日志查看，不能把 DagRun 开始当作实际开工。

[12:48 健康检查](../experiments/evidence/phase1/cdc/mysql_cdc_main_health_20261005124817577051.json)
五项通过，旧写入仍暂停，无活动批次，下一计划为 **2026-10-06 02:00**。
本轮检查没有手动触发或清理批次。再次确认自动执行与重试有效，但调度到执行之间
存在长时间间隔；具体原因未确定，连续准点运行仍未验收。未改动 Windows 电源设置。

### 2026-10-14 环境恢复检查

08:00 检查时 Docker 引擎不可用，使用原 D 盘恢复入口启动后，确认运行挂载仍指向
`tmp/cdc_main_daily_20261003103045`，未切换源码、重建数据或改动全局设置。
[08:01 启动后检查](../experiments/evidence/phase1/cdc/mysql_cdc_main_health_20261014080119533194.json)
记录了部分组件尚在启动；
[稍后复查](../experiments/evidence/phase1/cdc/mysql_cdc_main_health_20261014080157616361.json)
确认服务、调度、连接器和历史保留四项通过，仅 VM/HDFS 未通过。
直接 SSH 检查返回 `Connection closed by 192.168.21.131 port 22`，尚不能确认 VM
是否启动、地址是否仍正确或 SSH 是否就绪，已请求启动原 VM 或提供新地址。

调度元数据库最新成功记录仍为 10 月 5 日完成的批次，未发现此后成功记录；
恢复后自动启动 `scheduled__2026-10-04T18:00:00+00:00`，维表同步连接失败后进入
自动重试。此刻尚未完成新快照与主数仓更新，不能标记数据已刷新。
当前 Docker 不可用说明本次环境中断，但不能据此断言此前所有启动延迟的根因。

用户启动原 VM 后，SSH 已恢复，但 HDFS 端口拒绝连接。启动原 HDFS 服务并等待
安全模式自动关闭后，维表第三次自动尝试成功，快照捕获和主数仓更新均成功，
于 **08:30:29** 完成。[恢复批次](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_daily_runtime_20261014083000.json)
及[输入/SQL/全部源字段审计](../experiments/evidence/phase1/cdc/mysql_cdc_business_main_cutover_audit_20261014083000.json)
已归档，19,006 条有效事实及三层金额 215,364,002.57 元一致；
[完整压缩输入（受控清单）](../experiments/evidence/phase1/manifest.csv)（`mysql_cdc_business_main_input_20261014083000.json.gz`）保留。
本轮没有手动清理任务或触发 DAG，也没有主动修改源事实。

[08:31 运行检查](../experiments/evidence/phase1/cdc/mysql_cdc_main_health_20261014083130267920.json)五项通过。
调度器随后自动启动 `scheduled__2026-10-12T18:00:00+00:00`，检查时该批次仍在运行，
尚未验收完成。已完成批次的业务日期为 2026-10-05，但快照来自恢复时冻结的完整
事件历史；不能据此宣称停机期间每个日期都补跑成功。逐日补跑与准点稳定性仍未验收。

# Phase 2 架构设计：多工厂资产模型与统一能源指标中心（PR-12）

> 本文记录资产模型和指标中心的设计背景，起点是 `4e82357`。现在可在同一个项目中使用资产接口、决策工作台和多厂报告。启动和数据范围见 [项目首页](../README.md)。
>
> This design describes the asset hierarchy and metric catalog introduced after `4e82357`. The [English guide](../README.en.md) covers the integrated app and its data sources.

---

## 一、已批准的决策基线与四大架构硬约束

### 1.1 决策基线（1A + 2A + 3A）

| 决策项 | 批准方案 | 强制规则 |
|---|---|---|
| **多工厂默认策略** | **1A** | 单工厂环境允许默认解析为稳定业务标识 `P01`；多工厂环境**禁止静默混算**，必须显式传入 `plant_id` 或配置 `ENERGY_DEFAULT_PLANT_ID`，无法确定工厂时统一返回 **HTTP 422**。`P01` 必须是稳定业务主键，**严禁通过工厂名称或数据库首行/排序推断**。所有查询必须携带工厂上下文。 |
| **事实数据存储** | **2A** | 保留 `fact_energy_consumption` 作为**车间级能源总账**（升级支持 `plant_id`），新建独立表 `fact_meter_reading_daily` 承载**计量表级日数据**，通过 `rel_meter_asset` 建立带生效周期的绑定关系。建立明确统计粒度，严防表计/设备数据与车间总账重复累加，统一能源单位、倍率（CT/PT 变比）和计量方向。 |
| **分支与合并节奏** | **3A** | 先在 GitHub 完成 `phase1-gate-d → main` 的审核合并；再基于最新 `main` 创建 `phase2-p2a-architecture` 分支，依次落盘正式架构文档、实施 P2-A 数据模型、独立测试与提交。严禁绕过 Phase 1 合并验收。 |

### 1.2 四项强制数据治理约束

1. **资产层级必须支持历史变更（SCD Type 2 / 历史归属表）**：设备调拨（如从 A 车间调至 B 车间）、产线重组、表计换绑均不得覆盖历史归属，确保历史能耗报表完全可复现。资产归属与表计关联表必须包含 `effective_from`、`effective_to`、`is_active`。
2. **指标中心必须严格区分「指标定义」与「指标结果」**：统一指标注册表必须包含 `metric_code`、`metric_name`、`unit`、`aggregation_method`、`calculation_expression`、`data_grain`、`version`（单耗类指标强制绑定产量口径）；查询返回的结果对象独立承载计算值、上下文、版本与溯源摘要。
3. **所有数据查询必须共用统一 `AnalysisContext` 上下文契约**：统一包含 `group_id`、`plant_id`、`workshop_id`、`line_id`、`equipment_id`、`meter_id`、周期对象 `period`（兼容 `baseline_period`/`comparison_period`/`analysis_period`）及 `metric_codes`，贯穿 CSV、MySQL、FastAPI 与 HTML 报告。
4. **必须建立跨工厂防数据泄漏测试矩阵**：强制覆盖同名车间、同编号设备、未传 `plant_id`、非法 `plant_id`、跨厂关联查询、同周期跨厂对比六大必测场景。

---

## 二、只读勘察结论与现有代码复用映射

### 2.1 `phase1-gate-d` 现状盘点与结构缺口

| 层次 | 关键文件 | 当前实际实现 | Phase 2 需打通的缺口 |
|---|---|---|---|
| **数据库 Schema** | `sql/create_table.sql`、`sql/migrations/001_soft_delete_view.sql` | 单厂星型模型：3 张维表（`dim_workshop`、`dim_energy_type`、`dim_calendar`）、2 张事实表（`fact_energy_consumption`、`fact_production`）、1 张元数据表（`etl_watermark`）、5 个分析视图。 | 1. 缺少 `group`/`plant`/`line`/`equipment`/`meter` 实体及历史归属表；<br>2. `dim_workshop` 仅以 `workshop_code` 为主键，多厂同码会冲突；<br>3. `dim_energy_type` 系数无工厂与生效期版本；<br>4. 缺少 `schema_migrations` 版本化增量迁移机制。 |
| **领域上下文** | `domain/energy/analysis_context.py` | 已定义 `AnalysisContext(baseline_period, comparison_period, analysis_period, plant_id, workshop_id, equipment_id)`，但 `require_factory()` 对非空资产 ID 抛出 `UnsupportedScope`。 | 缺少 `group_id`、`line_id`、`meter_id`、`metric_codes`，且需从“护栏”升级为全链路统一查询上下文。 |
| **语义指标中心** | `governance/metrics.yaml`（v2）、`governance/catalog.py`、`governance/period_sql.py` | 已具备 7 个汇总/比率指标 + 29 条 SHA-256 强绑定 SQL 查询（Q01–Q29）；`period_sql.py` 实现了计算前日期 CTE 绑定；支持 CSV 快照清单校验。 | 1. 指标注册表缺标准化的 `metric_code`/`calculation_expression`/`data_grain`/`version` 结构；<br>2. 缺少电、水、气、蒸汽、压缩空气、柴油等单能源品种实物量指标；<br>3. `period_sql.py` 仅下推日期，未下推 `plant_id` 等作用域；<br>4. `snapshot_manifest` 未登记资产作用域。 |
| **FastAPI 实时接口** | `src/api.py`、`apps/api/dependencies.py`、`apps/api/routers/*.py`、`governance/mysql_source.py` | 支持 `ENERGY_DATA_BACKEND=mysql` 以 `READ ONLY` 事务实时查询；现有 15 条 OpenAPI 路径稳定。 | 1. `dependencies.py` 中 `source_context()` 在 MySQL 模式下写死返回 `DEFAULT_CONTEXT`，**无法传自定义周期与多厂筛选**；<br>2. `/api/v1/metrics` 等先全量查 Q28 再在 Python 内存过滤；<br>3. 无资产 CRUD 与多厂数据隔离鉴权层。 |
| **可复用设备/资产资产** | `streaming/device_simulator.py`、`tools/analyze_asset_energy.py`、`optimization/equipment_schedule.py` | 1. `DEVICE_FLEET` 已定义 W01–W08 共 19 台典型设备；<br>2. `analyze_asset_energy.py` 已确立 `is_submeter` 防重复累加与质量窗口理念；<br>3. `equipment_schedule.py` 已明确排程设备参数结构。 | 分散在脚本中，尚未沉淀为统一资产主数据表。 |

### 2.2 优先复用清单

- **直接沿用**：`governance/metrics.yaml` + `governance/catalog.py`、`governance/period_sql.py`（计算前 CTE 注入模式）、`governance/mysql_source.py`、`domain/energy/analysis_context.py`、`apps/api/routers/`（FastAPI `APIRouter` 模式）。
- **种子与建模复用**：
  - `streaming/device_simulator.py` 的 `DEVICE_FLEET`（19 台设备）作为默认工厂 `P01` 的设备主数据初始种子；
  - `tools/analyze_asset_energy.py` 的 `is_submeter`（主表/分表标识）与防跨表累加口径固化到计量表模型与指标中心；
  - `dim_equipment` 预留 `rated_power_kw`、`equipment_role`、`specs_json`，直接衔接 `optimization/equipment_schedule.py`（Phase 3 排程优化）。

---

## 三、多工厂统一资产 ER 模型设计

### 3.1 六层资产层级、历史归属与计量拓扑规则

1. **稳定业务主键与厂内编码分离（杜绝多厂主键碰撞）**：
   - 全局稳定主键：`group_id`（如 `G01`）、`plant_id`（如 `P01`）、`workshop_id`（如 `P01-W01`）、`line_id`（如 `P01-W01-L01`）、`equipment_id`（如 `P01-EQ-001`）、`meter_id`（如 `P01-M-001`）。
   - 允许不同工厂拥有相同的厂内编号与名称（如 `P01` 与 `P02` 同时拥有 `workshop_code = 'W01'` / “熔炼车间”以及 `equipment_code = 'EQ-001'`），通过 **`UNIQUE (plant_id, workshop_code)`**、**`UNIQUE (plant_id, equipment_code)`**、**`UNIQUE (plant_id, meter_code)`** 在库表层强制隔离。
2. **资产历史变更（强制约束 1）**：
   - 新增设备归属历史表 **`rel_equipment_assignment`**（含 `effective_from`、`effective_to`、`is_active`、`change_reason`）：设备在工厂内的车间/产线调拨通过关闭旧记录（写 `effective_to`、`is_active = 0`）并插入新记录完成；严禁跨工厂直接移动设备主键（跨厂调拨须办理退场 + 新厂入账并留关联溯源 `transferred_from_id`）。
   - `rel_meter_asset` 同样强制包含 `effective_from`、`effective_to`、`is_active`，支持换表、拆表、改挂资产且历史报表不漂移。
   - **区间防重叠不变量**：同一 `equipment_id` 在任意日期仅允许至多一条有效归属记录；同一 `meter_id` 对所有绑定资产的 `allocation_ratio` 之和在任意有效日期区间内不得超过 `1.0`。
3. **计量表口径、倍率与方向统一（决策 2A 补充要求）**：
   - `dim_meter` 显式记录：
     - `canonical_unit`（与 `dim_energy_type.unit` 一致的标准单位）、`raw_unit`（表计原始读数单位）、`unit_conversion_factor`（原始单位到标准单位换算系数）；
     - `multiplier`（仪表综合倍率，如电流/电压互感器 CT×PT 变比，默认 `1.0000`）；
     - `flow_direction`（计量方向：`consume` 消耗 / `generate` 自产或光伏发电 / `export` 外供或反送 / `net` 净计量）；
     - `meter_level`（`plant` / `workshop` / `line` / `equipment`）、`parent_meter_id`（表计树拓扑，严禁成环）、`is_submeter`、`include_in_plant_total`。
   - `fact_meter_reading_daily` 同时保存 `raw_reading_delta`（原始表底差值）、`multiplier_applied`（当日生效倍率）、`canonical_consumption`（统一单位和倍率后的标准消耗量 = `raw_reading_delta * multiplier_applied * unit_conversion_factor`）、`flow_direction`、`is_reliable_window`、`quality_flag`，确保原始读数可审计、统计口径全统一。
4. **严格区分总账粒度与表计粒度**：
   - `fact_energy_consumption`：**`workshop_day_energy` 粒度**，作为车间与全厂财务/统计总账；
   - `fact_meter_reading_daily`：**`meter_day` 粒度**，独立承载表计与设备级明细；
   - **禁止直接将 `fact_meter_reading_daily` 叠加到 `fact_energy_consumption`**，两者仅允许通过 `rel_meter_asset` 与 `include_in_plant_total` 进行对账（偏差率监控）或分项拆解。

### 3.2 完整 ER 图

```mermaid
erDiagram
    dim_group ||--o{ dim_plant : "owns"
    dim_plant ||--o{ dim_workshop : "contains"
    dim_workshop ||--o{ dim_line : "contains"
    dim_plant ||--o{ dim_equipment : "registers"
    dim_equipment ||--o{ rel_equipment_assignment : "assigned_over_time"
    dim_workshop ||--o{ rel_equipment_assignment : "receives"
    dim_line |o--o{ rel_equipment_assignment : "receives"

    dim_plant ||--o{ dim_meter : "installs"
    dim_energy_type ||--o{ dim_meter : "measures"
    dim_meter |o--o{ dim_meter : "parent_submeter"
    dim_meter ||--o{ rel_meter_asset : "binds_over_time"

    dim_plant ||--o{ dim_energy_factor_version : "overrides"
    dim_energy_type ||--o{ dim_energy_factor_version : "versioned_by"

    dim_plant ||--o{ fact_energy_consumption : "ledger"
    dim_workshop ||--o{ fact_energy_consumption : "ledger"
    dim_energy_type ||--o{ fact_energy_consumption : "ledger"
    dim_calendar ||--o{ fact_energy_consumption : "on_date"

    dim_plant ||--o{ fact_production : "produces"
    dim_workshop ||--o{ fact_production : "produces"
    dim_calendar ||--o{ fact_production : "on_date"

    dim_plant ||--o{ fact_meter_reading_daily : "meters"
    dim_meter ||--o{ fact_meter_reading_daily : "reads"
    dim_calendar ||--o{ fact_meter_reading_daily : "on_date"

    dim_group {
        varchar group_id PK
        varchar group_name
        varchar status
        datetime created_at
    }

    dim_plant {
        varchar plant_id PK
        varchar group_id FK
        varchar plant_code UK
        varchar plant_name
        varchar region
        varchar industry_type
        varchar timezone
        varchar status
        datetime created_at
    }

    dim_workshop {
        varchar workshop_id PK
        varchar plant_id FK
        varchar workshop_code
        varchar workshop_name
        varchar process_type
        tinyint is_continuous
        varchar output_unit
        decimal area_m2
        varchar manager
        varchar status
    }

    dim_line {
        varchar line_id PK
        varchar plant_id FK
        varchar workshop_id FK
        varchar line_code
        varchar line_name
        varchar status
    }

    dim_equipment {
        varchar equipment_id PK
        varchar plant_id FK
        varchar equipment_code
        varchar equipment_name
        varchar equipment_type
        varchar equipment_role
        decimal rated_power_kw
        json specs_json
        varchar status
    }

    rel_equipment_assignment {
        bigint id PK
        varchar plant_id FK
        varchar equipment_id FK
        varchar workshop_id FK
        varchar line_id FK
        date effective_from
        date effective_to
        tinyint is_active
        varchar change_reason
        datetime created_at
    }

    dim_meter {
        varchar meter_id PK
        varchar plant_id FK
        varchar energy_code FK
        varchar parent_meter_id FK
        varchar meter_code
        varchar meter_name
        varchar meter_level
        varchar raw_unit
        varchar canonical_unit
        decimal unit_conversion_factor
        decimal multiplier
        varchar flow_direction
        tinyint is_submeter
        tinyint include_in_plant_total
        varchar status
    }

    rel_meter_asset {
        bigint id PK
        varchar plant_id FK
        varchar meter_id FK
        varchar asset_type
        varchar asset_id
        decimal allocation_ratio
        date effective_from
        date effective_to
        tinyint is_active
        datetime created_at
    }

    dim_energy_factor_version {
        bigint id PK
        varchar plant_id FK
        varchar energy_code FK
        date effective_from
        date effective_to
        decimal std_coal_factor
        decimal co2_factor
        decimal reference_price
        varchar source_standard
    }

    fact_energy_consumption {
        bigint id PK
        varchar plant_id FK
        date record_date FK
        varchar workshop_code
        varchar workshop_id FK
        varchar energy_code FK
        decimal consumption
        decimal cost
        tinyint is_deleted
        datetime updated_at
    }

    fact_production {
        varchar plant_id PK
        date record_date PK
        varchar workshop_code PK
        varchar workshop_id FK
        decimal output_qty
        varchar output_unit
    }

    fact_meter_reading_daily {
        bigint id PK
        varchar plant_id FK
        varchar meter_id FK
        date record_date FK
        varchar energy_code FK
        decimal raw_reading_delta
        decimal multiplier_applied
        decimal canonical_consumption
        varchar canonical_unit
        varchar flow_direction
        decimal peak_kw
        tinyint is_reliable_window
        varchar quality_flag
        datetime updated_at
    }
```

### 3.3 视图演进与历史归属查询语义

- 现有 5 个核心视图（`v_energy_enriched`、`v_daily_workshop`、`v_monthly_workshop`、`v_unit_energy_baseline`、`v_unit_energy_cusum`）全部增加 `plant_id` 与 `workshop_id` 列，且 `v_unit_energy_baseline` 拟合分组与 `v_unit_energy_cusum` 窗口分区升级为 **`(plant_id, workshop_code)`**。单厂（`P01`）下输出与 Phase 1 逐字节一致。
- 新增只读视图 `v_current_equipment_assignment`（筛选 `is_active = 1 AND effective_to IS NULL`）与 `v_current_meter_binding` 供资产树快速展示；**任何历史日期统计必须按 `record_date >= effective_from AND (effective_to IS NULL OR record_date <= effective_to)` 关联历史表**，绝不使用当前归属视图回溯历史。

---

## 四、零破坏性数据库迁移方案

### 4.1 版本化迁移框架（无外部重依赖）

新增纯 `pymysql` + SQL 驱动的迁移机制，维护元数据表 `schema_migrations`（与 `etl_watermark` 同样**不随 `--init` 被 DROP**）：

```sql
CREATE TABLE IF NOT EXISTS schema_migrations (
    version      VARCHAR(32)  NOT NULL PRIMARY KEY,
    name         VARCHAR(128) NOT NULL,
    checksum     CHAR(64)     NOT NULL,
    applied_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 4.2 迁移脚本清单

1. `infrastructure/mysql/migrations/001_soft_delete_view.sql`：保留历史脚本，检测已有 `is_deleted` 列时自动登记基线。
2. `infrastructure/mysql/migrations/002_asset_hierarchy_and_meters.sql`：
   - 创建 `schema_migrations`、`dim_group`、`dim_plant`、`dim_line`、`dim_equipment`、`rel_equipment_assignment`、`dim_meter`、`rel_meter_asset`、`dim_energy_factor_version`、`fact_meter_reading_daily`；
   - 幂等写入稳定种子：`G01`（默认集团）、`P01`（默认工厂），以及来自 `DEVICE_FLEET` 的 19 台设备档案与生效归属记录（`effective_from = '2024-01-01'`、`effective_to = NULL`、`is_active = 1`）。
3. `infrastructure/mysql/migrations/003_multi_plant_facts_and_views.sql`：
   - 为 `dim_workshop`、`fact_energy_consumption`、`fact_production` 增加 `plant_id VARCHAR(16) NOT NULL DEFAULT 'P01'` 与 `workshop_id VARCHAR(32)`；
   - 回填 `workshop_id = CONCAT(plant_id, '-', workshop_code)`，校验零空值、零重复；
   - 升级唯一键与主键：`dim_workshop` 建立 `UNIQUE (plant_id, workshop_code)` + `UNIQUE (workshop_id)`；`fact_energy_consumption` 唯一键升级为 `(plant_id, record_date, workshop_code, energy_code)`；`fact_production` 主键升级为 `(plant_id, record_date, workshop_code)`；
   - 重建 5 个分析视图与 2 个当前归属便捷视图。
4. [004_plant_energy_factors.sql](../infrastructure/mysql/migrations/004_plant_energy_factors.sql) 更新 `v_energy_enriched`。按工厂、能源和记录日期选择有效版本，用于折标煤、碳排放和参考价。起止日均计入，结束日期为空表示长期有效。多条版本同时有效时，取生效日期最近的一条。若没有匹配版本，沿用能源品种默认值。实际单价与费用取自原始台账。

   Migration 004 selects the latest active factor version for each plant, energy code and reading date. Both date boundaries are inclusive. An open end stays valid until superseded. The view falls back to energy-type defaults when no version applies. Recorded unit prices and costs stay unchanged.

### 4.3 兼容性与双路径校验

- `python src/import_mysql.py --init --full --run-analysis` 保持原命令语义，`--init` 自动衔接所有迁移脚本；
- 新增 `python -m tools.migrate_db --check` / `--apply`，支持已有数据库无损在线升级，保留全部事实记录与 `etl_watermark`；
- `clean_data.py` 与 `import_mysql.py` 兼容不含 `plant_id` 列的旧 CSV（缺省赋 `'P01'`），并支持 `--plant-id` 参数与 CSV 内 `plant_id` 列；
- 迁移验收必测双路径（全新初始化 vs 旧版表灌数后在线升级），验证 29 份默认 SQL 导出与 Phase 1 基线**逐字节一致**且重复迁移幂等。

---

## 五、统一能源指标中心与上下文契约设计（P2-C）

### 5.1 统一查询上下文 `AnalysisContext`（强制约束 3）

在 `domain/energy/analysis_context.py` 中平滑扩展现有 `AnalysisContext`，所有新增字段均默认 `None` 以保持 100% 构造向后兼容：

```python
@dataclass(frozen=True)
class AnalysisContext:
    # 时间周期（保留 Phase 1 全部校验不变量）
    baseline_period: Period | None = Period(date(2024, 1, 1), date(2024, 12, 31))
    comparison_period: Period = Period(date(2025, 1, 1), date(2025, 12, 31))
    analysis_period: Period = Period(date(2024, 1, 1), date(2025, 12, 31))

    # 统一资产作用域（覆盖 6 层模型）
    group_id: str | None = None
    plant_id: str | None = None
    workshop_id: str | None = None
    line_id: str | None = None
    equipment_id: str | None = None
    meter_id: str | None = None

    # 指标选择集合（可选）
    metric_codes: tuple[str, ...] | None = None

    @property
    def period(self) -> Period:
        """当前分析主周期便捷访问器，等价于 analysis_period。"""
        return self.analysis_period
```

**上下文解析与冲突校验规则**：
- 所有 ID 必须是经白名单校验的非空业务编码；
- 若同时传入上下级资产 ID（例如 `plant_id = 'P01'` 与 `workshop_id = 'P02-W01'`），上下文解析器必须在查询执行前查资产主数据验证父子隶属一致，**跨厂不匹配直接拒绝（HTTP 422）**；
- 工厂上下文解析器 `resolve_plant_context(requested_plant_id, active_plant_ids, env_default_plant_id)` 严格执行决策 **1A**：
  1. 若请求显式传入 `plant_id`：校验其存在且已授权，否则 422/404/403；
  2. 若未传 `plant_id` 且库中仅有一个激活工厂 `P01`（注意：必须是显式业务 ID `'P01'`，禁止按首行推断）：解析为 `'P01'`；
  3. 若未传 `plant_id` 且存在多个激活工厂（或唯一工厂不是 `'P01'`）：仅当 `ENERGY_DEFAULT_PLANT_ID` 显式配置且命中激活工厂时使用该值，否则一律返回 **HTTP 422**。

### 5.2 指标定义与指标结果分离（强制约束 2）

基于现有 `governance/metrics.yaml`（v2）平滑演进为 **v3**，严格拆分**指标定义注册表（MetricDefinition）**与**指标计算结果（MetricResult）**：

1. **指标定义契约（Registry）**：每条注册指标必须包含标准字段（保留旧 `id` 作为 `metric_code` 的向后兼容别名）：
   - `metric_code`（唯一业务编码，如 `total_energy_tce`、`electricity_kwh`、`energy_intensity_kgce`）
   - `metric_name`（中文标准名称）
   - `unit`（标准计量单位）
   - `aggregation_method`（`sum` / `ratio_of_sums` / `weighted_avg` / `sql_result`）
   - `calculation_expression`（可读且可审计的标准公式表达式，如 `SUM(std_coal_kgce) / 1000`、`SUM(std_coal_kgce) / NULLIF(SUM(output_qty), 0)`）
   - `data_grain`（明确数据粒度：`workshop_day` / `workshop_day_energy` / `meter_day` / `plant_period`）
   - `version`（定义语义版本号，如 `2.0.0` / `3.0.0`）
   - `production_basis`（单耗类指标必填：声明产量来源表 `fact_production`、有效条件 `output_qty > 0`、`exclude_process: 公用工程` 及 `scope: single_workshop_only`，**严禁仅做无产量口径校验的简单除法**）
   - `additive_rules`（显式声明是否允许跨车间、跨工厂、跨分表聚合）

2. **核心指标覆盖清单（v3）**：
   - **既有保留**：`total_energy_tce`、`net_energy_tce`、`energy_intensity_kgce`、`total_cost_yuan`、`net_cost_yuan`、`total_carbon_tco2`、`net_carbon_tco2` 以及 29 条 `analysis_Q01`–`analysis_Q29`；
   - **新增分能源品种实物量指标**（粒度 `workshop_day_energy`）：`electricity_kwh`（E01）、`natural_gas_m3`（E02）、`steam_t`（E03）、`water_m3`（E04）、`compressed_air_m3`（E05）、`diesel_kg`（E06）；
   - **新增能效/碳/成本比率指标**：`electricity_intensity_kwh`（单耗电，绑定产量口径，限单车间）、`unit_cost_yuan`（单位产品能耗成本，限单车间）、`carbon_intensity_tco2_per_tce`、`energy_unit_price_actual`；
   - **新增表计级指标**（粒度 `meter_day`）：`meter_consumption_canonical`（仅统计 `is_reliable_window = 1` 且按 `flow_direction` 分口径，强制 `non_additive_across_submeters: true`）。

3. **指标结果契约（Result）**：所有指标接口返回统一结构（兼容原有字段，增量附加溯源块）：
   ```json
   {
     "definition": {
       "metric_code": "electricity_kwh",
       "metric_name": "工业用电量",
       "unit": "kWh",
       "aggregation_method": "sum",
       "calculation_expression": "SUM(consumption WHERE energy_code='E01')",
       "data_grain": "workshop_day_energy",
       "version": "3.0.0"
     },
     "context": {
       "plant_id": "P01",
       "workshop_id": "P01-W01",
       "analysis_period": "2025-01-01/2025-12-31"
     },
     "value": 1234567.89,
     "row_count": 365,
     "provenance": {
       "source": "mysql",
       "semantic_version": 3,
       "sql_sha256": "...",
       "computed_at": "2026-12-26T09:30:00+00:00"
     }
   }
   ```

### 5.3 计算前作用域下推（Scope Pushdown）

将 `governance/period_sql.py` 扩展为 `governance/scope_sql.py`（原模块保留兼容导出）：
- 当绑定 `AnalysisContext` 时，在 CTE 最内层（`v_energy_enriched`、`v_daily_workshop`、`fact_production`）同时注入 **`plant_id = %s` 与 `record_date BETWEEN %s AND %s`**（及可选 `workshop_id`），通过 MySQL 参数化绑定执行，绝不拼接原始字符串；
- 保证 Q03 排名占比、Q09 帕累托、Q25 产量基线回归、Q27 CUSUM 全部严格在目标工厂内部独立计算，杜绝跨厂数据串扰。

---

## 六、FastAPI 接口契约设计

### 6.1 保护既有 15 条 OpenAPI 路径

现有全部路径、HTTP 方法、默认参数和默认返回格式保持 100% 向后兼容；未传新参数时，在单厂默认环境下行为与 Phase 1 完全一致。

### 6.2 资产管理 API（P2-B，`apps/api/routers/assets.py`）

| 方法 | 路径 | 职责与关键校验 |
|---|---|---|
| `GET` | `/api/v1/assets/tree` | 按 `group_id` / `plant_id` / `as_of_date` 返回 6 层资产树（`as_of_date` 支持回看历史某天资产归属） |
| `GET` / `POST` | `/api/v1/assets/groups` | 集团管理 |
| `GET` / `POST` / `PATCH` | `/api/v1/assets/plants` / `/{plant_id}` | 工厂 CRUD；禁止物理删除已有事实数据的工厂 |
| `GET` / `POST` / `PATCH` | `/api/v1/assets/workshops` / `/{workshop_id}` | 车间 CRUD；校验 `(plant_id, workshop_code)` 唯一性 |
| `GET` / `POST` / `PATCH` | `/api/v1/assets/lines` / `/{line_id}` | 产线 CRUD；校验所属工厂与车间一致 |
| `GET` / `POST` / `PATCH` | `/api/v1/assets/equipment` / `/{equipment_id}` | 设备档案 CRUD（含 `rated_power_kw`、`equipment_role`、`specs_json`） |
| `GET` / `POST` | `/api/v1/assets/equipment/{equipment_id}/assignments` | 查询/变更设备归属历史（调拨车间或产线），自动关闭旧 `effective_to` 并校验同厂边界与区间不重叠 |
| `GET` / `POST` / `PATCH` | `/api/v1/assets/meters` / `/{meter_id}` | 计量表 CRUD（含单位、倍率、计量方向、防 `parent_meter_id` 成环校验） |
| `GET` / `POST` / `DELETE` | `/api/v1/assets/meters/{meter_id}/bindings` | 计量表与资产历史绑定（校验 `effective_from`/`effective_to`、同厂归属与分摊比例之和 `<= 1`） |

### 6.3 实时查询与自定义周期 API（P2-D）

- 解除 `apps/api/dependencies.py` 中 MySQL 后端固定 `DEFAULT_CONTEXT` 的硬编码；
- 为 `/api/v1/semantic/catalog`、`/api/v1/semantic/queries/{query_id}`、`/api/v1/semantic/metrics/{metric_id}`、`/api/v1/metrics`、`/api/v1/anomalies`、`/api/v1/report-summary` 增加统一可选上下文参数：`plant_id`、`workshop_id`、`line_id`、`equipment_id`、`meter_id`、`analysis_period`、`baseline_period`、`comparison_period`、`metric_codes`；
- MySQL 模式下直接在只读事务中执行作用域下推 SQL，不再把全量多年表拉进 Python 内存过滤；CSV 模式下严格核对 `semantic_manifest.json` 的周期与 `plant_id`，不一致明确返回 `422`；
- 新增 `GET /api/v1/plants/ranking`：跨工厂能耗、费用、碳排横向对比（受当前主体授权工厂列表过滤）。

### 6.4 多工厂权限与隔离（P2-E）

- 通过 `ENERGY_AUTH_MODE=disabled|token` 控制开关：默认 `disabled` 保持单机演示与全部历史测试无感兼容；开启 `token` 模式后解析 `Principal(role, allowed_plant_ids)`，访问未授权 `plant_id` 统一返回 **HTTP 403**，不泄露目标工厂是否存在，并写资产变更审计日志。

---

## 七、正式执行顺序与 Gate 拆解

严格按以下 6 步推进，每个阶段独立分支、独立测试、独立验收：

| 顺序 | 阶段 | 前置条件 | 核心交付物 |
|---|---|---|---|
| **1** | **PR-11 合并验收** | 已推送 `phase1-gate-d`（`4e82357`） | GitHub 审核 CI、差异与历史兼容性后合并 `phase1-gate-d → main`（合并前不修改 `main`） |
| **2** | **PR-12 / P2-A 文档落盘** | 步骤 1 完成 | 基于最新 `main` 建分支 `phase2-p2a-architecture`，提交正式 `docs/phase2-architecture.md` |
| **3** | **P2-A 数据模型与上下文实施** | 步骤 2 完成 | 1. 新增 `domain/assets/`（6 层实体、历史归属/表计防环与倍率校验、工厂上下文解析器 1A）；<br>2. 扩展 `domain/energy/analysis_context.py` 支持完整上下文契约；<br>3. 编写 `sql/migrations/002_*` 与 `003_*` 及迁移工具 `tools/migrate_db.py` 并在隔离 MySQL 完成双路径迁移测试 |
| **4** | **P2-B 资产 CRUD 与工厂上下文解析 API** | 步骤 3 验收通过 | 新增 `apps/api/routers/assets.py`、资产仓储层与工厂上下文依赖注入；完成资产调拨历史与防跨厂绑定的集成测试 |
| **5** | **P2-C / P2-D 统一指标中心与实时自定义周期 API** | 步骤 4 验收通过 | 升级 `governance/metrics.yaml`（v3 定义与结果分离）、`governance/scope_sql.py` 作用域下推、全分析 API 支持 MySQL 实时自定义周期与多厂查询、新增 `/api/v1/plants/ranking` |
| **6** | **P2-E 全链路验收** | 步骤 5 验收通过 | 多工厂权限隔离、审计日志、多工厂离线报告兼容、跨厂防泄漏测试矩阵全绿、性能基准与 613/635/718 基线全量回归 |

---

## 八、回归测试与跨工厂防泄漏验收标准

### 8.1 Phase 1 既有基线保护（每个 Gate 必跑）

- 无产物冷启动离线测试：`python -m pytest -q` → **≥ 613 passed, 0 failed**
- 含历史证据复核离线测试：`python -m pytest -q tests --phase1-archive` → **≥ 635 passed, 0 failed**
- 隔离 MySQL 全量测试：`python -m pytest -q -m db` + 全套回归 → **≥ 718 passed, 0 failed**，29 份默认 SQL 导出与 Phase 1 基线**逐字节一致**
- 既有 15 条 OpenAPI 路径与默认报告核心数字（`63,759.63 tce`、731 天、8 车间、6 能源）零偏移

### 8.2 跨工厂防数据泄漏强制测试矩阵（强制约束 4）

新增独立测试集 `tests/test_multi_plant_isolation.py`（覆盖离线契约与 MySQL 隔离双模式），**以下 6 类场景全部必须通过**：

| 编号 | 必测场景 | 构造方式 | 预期行为 |
|---|---|---|---|
| **ISO-01** | **两个工厂存在同名车间** | 构造 `P01` 与 `P02`，均含 `workshop_code = 'W01'`、名称“熔炼车间”，填入不同能耗与产量 | 查 `P01` 仅返回 `P01` 数据且回归/CUSUM 零漂移；查 `P02` 仅返回 `P02` 数据；绝不合并聚合 |
| **ISO-02** | **两个工厂存在相同设备编号** | `P01` 与 `P02` 均注册 `equipment_code = 'EQ-001'` 并分别绑定本厂表计 | 各自全局主键（`P01-EQ-001` / `P02-EQ-001`）独立存在；按 `plant_id` 查询与读写互不串扰 |
| **ISO-03** | **多厂环境下未传 `plant_id`** | 库内存在激活的 `P01` + `P02`，且未设置 `ENERGY_DEFAULT_PLANT_ID` | 调用单厂口径 API（`/api/v1/metrics`、`/api/v1/semantic/queries/Q01` 等）返回 **HTTP 422**，拒绝静默混算 |
| **ISO-04** | **非法 / 不存在 / 越权 `plant_id`** | 传入含非法字符的 `plant_id`（如 `P01' OR 1=1`）、不存在的 `P99`、或当前主体无权的 `P02` | 非法格式返回 **422**；不存在返回 **404/422**；无权限返回 **403** 且不泄露目标厂是否存在 |
| **ISO-05** | **跨工厂关联查询与跨厂绑定** | ① 查询传 `plant_id=P01` + `workshop_id=P02-W01`；② 尝试将 `P01` 的表计绑定到 `P02` 的设备，或将 `P01` 设备调拨到 `P02` 车间 | 一律拒绝（**HTTP 422**），数据库写入回滚，不允许跨厂外键污染 |
| **ISO-06** | **不同工厂相同时间段指标对比** | 同一 `analysis_period = 2025-01-01/2025-06-30`，分别查 `P01`、`P02` 及 `/api/v1/plants/ranking` | 各厂指标独立等于自身事实表手工复算值；设备在区间中途调拨车间时，调拨日前归原车间、调拨日起归新车间，历史总账守恒 |

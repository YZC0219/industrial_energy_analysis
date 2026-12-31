# 企业级遥测接入、范围二碳核算与投资组合闭环架构

[English](#english) · [全栈部署指南](fullstack-deployment.md) · [跨厂投资组合优化](opsd-portfolio-optimization.md)

本文档说明 EnergyTrace 如何将真实企业电表遥测数据通过增量入库、5 维质量监控、范围二（Scope 2）电网碳核算与 24 小时移峰仿真，直接桥接到跨厂 0-1 MILP 投资组合优化与蒙特卡洛不确定性压力测试。全链路均满足只读决策约束（`device_control: false`），不直接控制现场设备。

```mermaid
flowchart LR
    A["企业电表 CSV / JSON\n(POST /data/ingest)"] --> B["EnterpriseDataStore\n水位线 · 哈希幂等 · 隔离区"]
    B --> C["5 维质量体检\n(GET /data/quality/{plant_id})"]
    B --> D["24h 曲线 · TOU · Scope 2 碳核算\n移峰仿真 (GET /data/analytics/{plant_id})"]
    D --> E["项目候选桥接\n(POST /data/portfolio-candidates/{plant_id})"]
    E --> F["跨厂 0-1 MILP 优化\n(/opsd/portfolio/optimize)"]
    E --> G["蒙特卡洛不确定性压测\n(/opsd/portfolio/uncertainty/*)"]
```

---

## 一、企业遥测增量入库、水位线、隔离区与 5 维质量监控

核心实现位于 `pipelines/ingestion/enterprise_ingest.py`（`EnterpriseDataStore`，SQLite WAL 模式），路由挂载于 `/api/v2/decisions/data`（`apps/api/routers/enterprise_data.py`）。

### 1.1 API 接口清单

| 方法与路径 | 说明 | 权限要求 |
|---|---|---|
| `GET /api/v2/decisions/data/plants` | 列出当前账号可见的企业工厂及最新水位线、清洁行数、隔离数、质量分 | 已认证读者（按工厂过滤） |
| `GET /api/v2/decisions/data/template.csv` | 下载 UTF-8 CSV 模板；传 `?sample=true` 返回 24 小时双电表示例数据 | 已认证读者 |
| `POST /api/v2/decisions/data/ingest` | 接收 `csv` 或 `records` 批量入库，支持 `mode=incremental \| backfill`、`dry_run`、`allow_update` | 写权限 + 目标工厂授权 |
| `GET /api/v2/decisions/data/quality/{plant_id}` | 返回 5 维质量评分、缺失时段 `gap_windows`、近期批次及隔离样例 | 读者 + 目标工厂授权 |
| `GET /api/v2/decisions/data/quarantine/{plant_id}` | 分页查看隔离行（`limit` 范围 `1..500`，默认 `50`） | 读者 + 目标工厂授权 |

### 1.2 增量水位线、幂等与隔离机制

- **主键与哈希幂等**：清洁表 `meter_telemetry` 以 `(plant_id, meter_id, timestamp_utc)` 为复合主键，对 `(kwh, kw, tariff_yuan_per_kwh, temperature_c)` 计算 SHA-256 `content_hash`。重复投递相同读数计入 `unchanged_rows`，不产生脏写。
- **水位线与迟到数据**：按工厂维护 `watermark_before` / `watermark_after`（`MAX(timestamp_utc)`）；早于当前水位线的新增/更新记录会被统计为 `late_arriving_rows`。
- **增量冲突保护**：`mode="incremental"` 下若既有主键收到不同数值，默认拒绝覆盖并写入 `telemetry_quarantine`（`error_code="conflict_existing_record"`）；需显式使用 `mode="backfill"` 或 `allow_update=true` 方可回补历史记录。
- **行级隔离（不阻断清洁行）**：缺少电表号（`missing_meter_id`）、非 ISO-8601 时间戳（`invalid_timestamp`）、非有限数值（`invalid_number`）、负电量（`negative_kwh`）、超量程电量（`out_of_range_kwh`，上限 `1e7`）、电价越界（`out_of_range_tariff`，`[0, 50]`）或气温越界（`out_of_range_temp`，`[-60, 80]`）的行自动路由到隔离表，保留原始 JSON 与行号供排查。

### 1.3 5 维数据质量评分（A/B/C/D）

综合质量分 `quality_score` 为 5 项加权得分（A ≥ 90，B ≥ 75，C ≥ 60，D < 60）：

| 维度 | 权重 | 核心判据 |
|---|---:|---|
| 完整性（`completeness`） | 30% | 逐表按小时检查连续性，汇总缺失小时与 Top 10 `gap_windows` |
| 有效性（`validity`） | 30% | 清洁行占比 `clean / (clean + quarantined)` × 极端毛刺（5σ 与 3×IQR 双判据）惩罚 |
| 及时性（`timeliness`） | 15% | 最新水位线存在性及迟到数据占比（`late_arriving_ratio`）扣分 |
| 一致性（`consistency`） | 15% | 跨批次冲突率（`conflict_rate`）与重复率（`duplicate_rate`）扣分 |
| 覆盖度（`coverage`） | 10% | 活跃电表数与清洁小时样本覆盖度 |

---

## 二、范围二（Scope 2）区域电网碳核算与口径诚实隔离

核心实现位于 `domain/carbon/emissions.py`，参考因子查询接口为 `GET /api/v2/decisions/data/carbon-factors`。

- **内置区域电网排放因子（`kgCO₂/kWh`）**：默认 `CN_NATIONAL`（`0.5703`），涵盖华东 `CN_EAST`（`0.5580`）、华北 `CN_NORTH`（`0.6650`）、南方 `CN_SOUTH`（`0.4510`）、华中 `CN_CENTRAL`（`0.4920`）、西北 `CN_NORTHWEST`（`0.6180`）、东北 `CN_NORTHEAST`（`0.6420`），以及 `DE_GRID`（`0.3800`）和 `EU_AVG`（`0.2510`）。支持 `custom_factor_kg_per_kwh`（`[0, 2.5]`）自定义覆盖及碳价 `carbon_price_yuan_per_tco2`（默认 `90.0` 元/tCO₂）。
- **两套碳核算口径严格分离（绝不混淆）**：
  1. **位置法（Location-based Scope 2）**：按区域平均排放因子乘以总用电量计算。**对于能量守恒的纯移峰方案（总电量变化 `< 1e-6 kWh`），位置法直接减排量严格归零（`0.0`）**；只有总用电量实际下降的措施（如尖峰压降或变频/基荷提效）才计入位置法直接减排与碳收益。
  2. **峰谷边际电网碳排放估算（Marginal Grid Estimate）**：将 24 小时分时电价映射为峰/平/谷保守边际排放乘数（`1.12× / 1.00× / 0.88×`；若 24 小时为单一平价则恒为 `1.00×`，不凭空制造减排差额），单独列示 `marginal_grid_reduction_tco2` 与参考碳价值，不并入直接位置法减排。
- **一年期边际减排成本（MAC）**：`compute_marginal_abatement_cost` 按 `(upfront_yuan - annual_net_saving_yuan) / annual_co2_reduction_tco2` 计算（元/tCO₂）；负值表示“减碳同时净盈利”，直接减排量为 0 时返回 `null`。

---

## 三、24 小时负荷画像、分时拆解、异常时段与移峰仿真

接口 `GET /api/v2/decisions/data/analytics/{plant_id}`（实现见 `apps/enterprise_analytics.py`）支持按 `region`、`custom_factor_kg_per_kwh`、`carbon_price_yuan_per_tco2`、`block_hours`、`runs_per_year`（默认 `260`）、`meter_id` 和 `date_utc` 筛选：

- **24 小时典型日负荷与电价来源标注**：按 UTC 小时聚合清洁读数，如实返回 `tariff_source`（`ingested` / `mixed` / `default_tou_fallback`；未上传电价时使用中国三段工业参考电价 `1.18 / 0.78 / 0.38` 元/kWh 兜底）。
- **TOU 峰平谷拆解与分表碳足迹**：输出 `tou_breakdown`（各时段小时集合、电量/电费占比与均价）及 `meter_breakdown`（逐表电量、峰值功率、电费与 Scope 2 排放）。
- **异常高耗能时段识别**：当有效时间片 ≥ 8 时，标出超过均值 + 2σ 的尖峰时间点（按 z-score 降序取前 10 个写入 `anomaly_hours`）。
- **精确移峰优化仿真**：调用 `intelligence.optimization.grid_shift.schedule` 批量计算 5% / 10% / 20% 窗口移峰、10% 全天（24h）套利移峰，以及高电价 3 小时尖峰压降 10%（显式标记 `requires_idle_confirm: true`）。返回结果统一标注 `is_estimate: true` 与 `device_control: false`。

---

## 四、向跨厂 0-1 MILP 投资组合与蒙特卡洛压测的闭环桥接

接口 `POST /api/v2/decisions/data/portfolio-candidates/{plant_id}`（`build_portfolio_candidates`）将企业遥测分析结果自动转化为下游决策引擎的标准载荷：

1. **互斥移峰候选组**：将移峰情景映射为互斥项目组（`group: "{plant_id}:shift"` 与 `"{plant_id}:curtail"`），仅位置法直接减排量折算碳收益进入净收益估算。
2. **分表直接提效候选组**：对用电量前 3 的重负荷电表生成 5%–6% 变频/基荷提效方案（`group: "{plant_id}:meter:{meter_id}"`），附带对应的位置法减排量与 MAC。
3. **直连跨厂 0-1 MILP 投资组合**：输出标准 `projects`（`CustomProject[]`）与按约 72% 满额投资约束生成的推荐 `policy`，可直接送入 `/api/v2/decisions/opsd/portfolio/optimize` 生成预算有效前沿、SHA-256 立项审批与原子下发。
4. **直连蒙特卡洛不确定性压测**：输出已剔除未确认停机项的 `uncertainty_items`，对接 `intelligence/optimization/portfolio_uncertainty.py` 对应的三组压测接口：
   - `GET /api/v2/decisions/opsd/portfolio/uncertainty/demo`
   - `POST /api/v2/decisions/opsd/portfolio/uncertainty/analyze`
   - `POST /api/v2/decisions/opsd/portfolio/uncertainty/proposals/{proposal_id}`

   在固定 `seed` 下以纯 Python 确定性执行随机抽样，输出 `P05/P10/P50/P90/P95`、`CVaR90`、净收益为正概率、盈亏平衡电价冲击、项目方差贡献拆解及电价 × 预测误差二维压力矩阵（明确标记 `is_simulation: true`, `is_actual: false`）。

---

## 五、工厂级 RBAC/JWT 隔离、持久化与 Prometheus 可观测性

### 5.1 工厂级权限与多租户隔离（`apps/api/auth.py`）

- 完整支持 `ENERGY_AUTH_MODE=disabled | token | jwt` 三种模式。
- **读隔离**：`GET /plants` 仅返回 `principal.allows_plant(plant_id)` 允许的工厂；`/quality/{plant_id}`、`/quarantine/{plant_id}`、`/analytics/{plant_id}` 与 `/portfolio-candidates/{plant_id}` 均强制执行 `authorize_plant(principal, plant_id)`，越权返回 `403`。
- **写保护**：`POST /ingest` 除工厂范围校验外，额外执行 `require_writer(principal)`，仅 `group_admin` 与 `plant_admin` 可写入，`plant_viewer` 被拒绝。

### 5.2 数据库持久化配置（`ENERGY_ENTERPRISE_DB`）

| 运行模式 | SQLite 路径 | 持久化说明 |
|---|---|---|
| 默认本地运行 | `var/enterprise_data.db` | 未设置 `ENERGY_ENTERPRISE_DB` 时的默认路径 |
| 演示模式（`python -m apps.platform --demo`） | `var/demo-enterprise.sqlite3` | 与生产数据隔离，独立保存演示工厂数据 |
| Docker Compose 全栈栈 | `/var/lib/energytrace/enterprise_data.db` | 挂载于 `decisions_data:/var/lib/energytrace` 持久卷，重启不丢失 |

### 5.3 Ops 健康检查与 Prometheus 指标（`apps/api/routers/ops.py`）

- **就绪探针**：`GET /api/v2/decisions/ops/health`（免鉴权，不泄漏密钥或宿主路径，且以只读方式探测 SQLite，绝不隐式建库），返回 `enterprise_db_exists` 与整体状态。
- **监控指标**：`GET /api/v2/decisions/ops/metrics`（受平台鉴权保护，Prometheus 0.0.4 文本格式）暴露：
  - `energytrace_enterprise_plants_total`（gauge）：已注册企业工厂总数
  - `energytrace_enterprise_telemetry_rows_total`（gauge）：已入库清洁遥测总行数
  - HTTP 路由低基数聚合：将 `/api/v2/decisions/data/{quality|quarantine|analytics|portfolio-candidates}/{plant_id}` 归一为模板标签，避免按工厂 ID 导致指标基数爆炸。

### 5.4 本地验证命令

```bash
python -m pytest -q tests/test_enterprise_data.py tests/test_enterprise_analytics_carbon.py tests/test_portfolio_uncertainty.py tests/test_ops_observability.py
python -m tools.verify_fullstack_e2e --skip-npm
```

---

## English

This reference documents how EnergyTrace closes the engineering loop from raw enterprise meter telemetry to 5-dimension quality monitoring, Scope 2 regional grid carbon accounting, 24-hour peak-shift simulation, cross-plant 0-1 MILP portfolio optimization, and Monte Carlo uncertainty stress-testing. Every analytics and optimization response enforces read-only advisory boundaries (`device_control: false`).

### 1. Enterprise Telemetry Ingestion, Watermark, Quarantine & 5-D Quality Monitor

Implemented in `pipelines/ingestion/enterprise_ingest.py` (`EnterpriseDataStore`, SQLite WAL) and exposed under `/api/v2/decisions/data` (`apps/api/routers/enterprise_data.py`):

- **Routes**:
  - `GET /api/v2/decisions/data/plants`: lists caller-visible plants with watermark, clean row counts, quarantine count, and latest quality score/grade.
  - `GET /api/v2/decisions/data/template.csv`: UTF-8 CSV template (`?sample=true` returns a 24h two-meter industrial sample).
  - `POST /api/v2/decisions/data/ingest`: ingests `csv` or `records` with `mode="incremental" | "backfill"`, `dry_run`, and `allow_update`.
  - `GET /api/v2/decisions/data/quality/{plant_id}`: returns the 5-dimension quality scorecard, top 10 `gap_windows`, recent batches, and quarantine samples.
  - `GET /api/v2/decisions/data/quarantine/{plant_id}`: paginated quarantine inspection (`limit` in `1..500`, default `50`).
- **Idempotency, Watermarks & Quarantine**:
  - Composite primary key `(plant_id, meter_id, timestamp_utc)` with SHA-256 `content_hash` deduplicates identical retries (`unchanged_rows`).
  - Tracks per-plant `watermark_before` / `watermark_after` (`MAX(timestamp_utc)`) and flags records earlier than `watermark_before` as `late_arriving_rows`.
  - `incremental` mode refuses silent overwrites on conflicting keys (`conflict_existing_record` in `telemetry_quarantine`); historical corrections require `mode="backfill"` or `allow_update=true`.
  - Row-level validation quarantines invalid rows (`missing_meter_id`, `invalid_timestamp`, `invalid_number`, `negative_kwh`, `out_of_range_kwh`, `out_of_range_tariff`, `out_of_range_temp`) without blocking clean rows.
- **5-D Quality Score (Grade A ≥ 90, B ≥ 75, C ≥ 60, D < 60)**:
  - Weighted composite of **Completeness (30%)** (hourly gap windows), **Validity (30%)** (clean ratio & 5σ/3×IQR spike penalty), **Timeliness (15%)** (watermark & late-arriving ratio), **Consistency (15%)** (conflict & duplicate rates), and **Coverage (10%)** (active meters & clean row coverage).

### 2. Scope 2 Carbon Accounting & Honest Convention Separation

Implemented in `domain/carbon/emissions.py` and exposed via `GET /api/v2/decisions/data/carbon-factors`:

- **Grid Emission Factors (`kgCO₂/kWh`)**: Built-in regional factors for `CN_NATIONAL` (`0.5703`, default), `CN_EAST` (`0.5580`), `CN_NORTH` (`0.6650`), `CN_SOUTH` (`0.4510`), `CN_CENTRAL` (`0.4920`), `CN_NORTHWEST` (`0.6180`), `CN_NORTHEAST` (`0.6420`), `DE_GRID` (`0.3800`), and `EU_AVG` (`0.2510`), plus `custom_factor_kg_per_kwh` (`[0, 2.5]`) and configurable `carbon_price_yuan_per_tco2` (default `90.0`).
- **Strict Separation of Accounting Conventions**:
  - **Location-based Scope 2**: flat regional average factor applied to total kWh. Pure energy-conserving load shifts (`abs(before_kwh - after_kwh) < 1e-6`) explicitly snap to **exact `0.0` location-based CO₂ reduction**; only direct kWh reductions (peak curtailment or meter efficiency) accrue location-based abatement and carbon monetary value.
  - **Peak/Valley Marginal Grid Estimate**: maps TOU tiers to conservative marginal intensity multipliers (`1.12×` peak / `1.00×` flat / `0.88×` valley; flat `1.00×` if tariffs are uniform) and reports `marginal_grid_reduction_tco2` separately without mixing it into direct Scope 2 totals.
- **1-Year Marginal Abatement Cost (MAC)**: `(upfront_yuan - annual_net_saving_yuan) / annual_co2_reduction_tco2` (negative MAC indicates profitable abatement; `null` when direct CO₂ abatement is zero).

### 3. 24h Diurnal Profile, TOU Breakdown, Anomaly Hours & Peak-Shift Simulation

Served by `GET /api/v2/decisions/data/analytics/{plant_id}` (`apps/enterprise_analytics.py`):

- Aggregates clean telemetry into a representative 24-hour diurnal curve, transparently tagging `tariff_source` (`ingested`, `mixed`, or `default_tou_fallback` using China 3-tier industrial fallback rates `1.18 / 0.78 / 0.38` CNY/kWh).
- Produces `tou_breakdown` (peak/flat/valley kWh and cost shares), `meter_breakdown` (per-meter kWh, peak kW, cost, and Scope 2 tCO₂), and top-10 `anomaly_hours` exceeding `mean + 2σ` (when ≥ 8 timestamps exist).
- Runs exact peak-shift scheduling via `intelligence.optimization.grid_shift.schedule` (`shift_5pct`, `shift_10pct`, `shift_20pct`, `shift_10pct_24h`, and `peak_curtail_10pct` marked `requires_idle_confirm: true`), always labeled `is_estimate: true` and `device_control: false`.

### 4. Closed-Loop Bridge to Portfolio 0-1 MILP & Monte Carlo Uncertainty

Served by `POST /api/v2/decisions/data/portfolio-candidates/{plant_id}`:

- Synthesizes mutually exclusive shift options (`{plant_id}:shift`, `{plant_id}:curtail`) and top-3 heavy-meter direct efficiency projects (`{plant_id}:meter:{meter_id}`, 5%–6% VFD/baseload trim) into:
  - `projects` (`CustomProject[]`) and a constrained recommended `policy` ready for Cross-Plant 0-1 MILP optimization (`/api/v2/decisions/opsd/portfolio/optimize`), SHA-256 approval, and atomic dispatch.
  - `uncertainty_items` ready for Monte Carlo uncertainty & deterministic stress testing (`/api/v2/decisions/opsd/portfolio/uncertainty/demo`, `/analyze`, `/proposals/{proposal_id}` backed by `intelligence/optimization/portfolio_uncertainty.py`), delivering deterministic seeded quantiles (`P05`–`P95`), `CVaR90`, break-even tariff shock, per-project variance attribution, and a 2D tariff × forecast shock grid (`is_simulation: true`, `is_actual: false`).
  - `carbon_details` listing annual location-based tCO₂, marginal grid tCO₂, and MAC per candidate.

### 5. Plant-Scoped RBAC/JWT Isolation, Persistence & Prometheus Observability

- **RBAC & Tenant Isolation (`apps/api/auth.py`)**: Works seamlessly across `ENERGY_AUTH_MODE=disabled | token | jwt`. `GET /plants` filters by `principal.allows_plant(...)`; plant-scoped read/analytics routes enforce `authorize_plant(...)`; `POST /ingest` additionally enforces `require_writer(...)` (`group_admin` / `plant_admin` only).
- **Persistence (`ENERGY_ENTERPRISE_DB`)**: Defaults to `var/enterprise_data.db`, isolated to `var/demo-enterprise.sqlite3` under `python -m apps.platform --demo`, and persisted at `/var/lib/energytrace/enterprise_data.db` on the `decisions_data` Docker volume in `infrastructure/docker/fullstack/docker-compose.fullstack.yml`.
- **Observability (`apps/api/routers/ops.py`)**:
  - `GET /api/v2/decisions/ops/health` probes SQLite read-only (`enterprise_db_exists`) without creating files or leaking paths/secrets.
  - `GET /api/v2/decisions/ops/metrics` exposes `energytrace_enterprise_plants_total` and `energytrace_enterprise_telemetry_rows_total` gauges alongside low-cardinality HTTP route templates for `/api/v2/decisions/data/{quality|quarantine|analytics|portfolio-candidates}/{plant_id}`.

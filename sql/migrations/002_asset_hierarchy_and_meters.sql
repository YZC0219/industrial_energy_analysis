-- =============================================================================
-- Migration 002: 多工厂统一资产层级、历史归属、计量表拓扑与审计日志
-- MySQL 8.0+ / InnoDB / utf8mb4
--
-- 设计原则:
--   1. 100% 幂等 (CREATE TABLE IF NOT EXISTS + INSERT IGNORE INTO)
--   2. 严格区分车间级总账 (fact_energy_consumption) 与表计级日读数 (fact_meter_reading_daily)
--   3. 历史归属表 (rel_equipment_assignment / rel_meter_asset) 强制包含
--      effective_from / effective_to / is_active (SCD Type 2)
--   4. 种子数据复用 streaming/device_simulator.py 中的 DEVICE_FLEET (19 台设备)
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 0. 迁移版本元数据表 (不随 --init 删除)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_migrations (
    version      VARCHAR(32)  NOT NULL COMMENT '迁移版本号',
    name         VARCHAR(128) NOT NULL COMMENT '迁移脚本名称',
    checksum     CHAR(64)     NOT NULL COMMENT 'SHA-256 校验和',
    applied_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '应用时间',
    PRIMARY KEY (version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据库迁移版本记录(不随 --init 删除)';


-- -----------------------------------------------------------------------------
-- 1. 集团维表 (Level 1)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_group (
    group_id     VARCHAR(16)  NOT NULL COMMENT '集团稳定业务主键',
    group_name   VARCHAR(128) NOT NULL COMMENT '集团名称',
    status       VARCHAR(16)  NOT NULL DEFAULT 'active' COMMENT '状态: active/inactive',
    created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (group_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='集团主数据';

INSERT IGNORE INTO dim_group (group_id, group_name, status)
VALUES ('G01', '默认能源集团', 'active');


-- -----------------------------------------------------------------------------
-- 2. 工厂维表 (Level 2)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_plant (
    plant_id      VARCHAR(16)  NOT NULL COMMENT '工厂稳定业务主键',
    group_id      VARCHAR(16)  NOT NULL COMMENT '所属集团ID',
    plant_code    VARCHAR(32)  NOT NULL COMMENT '工厂业务编码',
    plant_name    VARCHAR(128) NOT NULL COMMENT '工厂名称',
    region        VARCHAR(64)  NULL     COMMENT '所在区域',
    industry_type VARCHAR(64)  NULL     COMMENT '行业类型',
    timezone      VARCHAR(64)  NOT NULL DEFAULT 'Asia/Shanghai' COMMENT '时区',
    status        VARCHAR(16)  NOT NULL DEFAULT 'active' COMMENT '状态: active/inactive',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (plant_id),
    UNIQUE KEY uk_plant_code (plant_code),
    KEY idx_plant_group (group_id),
    KEY idx_plant_status (status),
    CONSTRAINT fk_plant_group FOREIGN KEY (group_id) REFERENCES dim_group (group_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工厂主数据';

INSERT IGNORE INTO dim_plant
    (plant_id, group_id, plant_code, plant_name, region, industry_type, timezone, status)
VALUES
    ('P01', 'G01', 'P01', '默认示范工厂', '华东', '离散制造', 'Asia/Shanghai', 'active');


-- -----------------------------------------------------------------------------
-- 3. 产线维表 (Level 4; Level 3 dim_workshop 在 Migration 003 升级多厂主键后挂接外键)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_line (
    line_id      VARCHAR(64)  NOT NULL COMMENT '产线稳定业务主键',
    plant_id     VARCHAR(16)  NOT NULL COMMENT '所属工厂ID',
    workshop_id  VARCHAR(32)  NOT NULL COMMENT '所属车间ID',
    line_code    VARCHAR(32)  NOT NULL COMMENT '厂内产线编码',
    line_name    VARCHAR(128) NOT NULL COMMENT '产线名称',
    status       VARCHAR(16)  NOT NULL DEFAULT 'active' COMMENT '状态: active/inactive',
    created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (line_id),
    UNIQUE KEY uk_plant_line_code (plant_id, line_code),
    KEY idx_line_plant_ws (plant_id, workshop_id),
    KEY idx_line_ws (workshop_id),
    CONSTRAINT fk_line_plant FOREIGN KEY (plant_id) REFERENCES dim_plant (plant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='产线主数据';


-- -----------------------------------------------------------------------------
-- 4. 设备档案维表 (Level 5)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_equipment (
    equipment_id   VARCHAR(64)   NOT NULL COMMENT '设备稳定业务主键',
    plant_id       VARCHAR(16)   NOT NULL COMMENT '所属工厂ID',
    equipment_code VARCHAR(64)   NOT NULL COMMENT '厂内设备编码',
    equipment_name VARCHAR(128)  NOT NULL COMMENT '设备名称',
    equipment_type VARCHAR(64)   NOT NULL DEFAULT 'general' COMMENT '设备类型',
    equipment_role VARCHAR(32)   NOT NULL DEFAULT 'process' COMMENT '设备角色: process/drive/aux',
    rated_power_kw DECIMAL(12,3) NULL     COMMENT '额定功率(kW)',
    specs_json     JSON          NULL     COMMENT '扩展参数JSON(share/idle_frac/排程参数等)',
    status         VARCHAR(16)   NOT NULL DEFAULT 'active' COMMENT '状态: active/inactive/retired',
    created_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (equipment_id),
    UNIQUE KEY uk_plant_equipment_code (plant_id, equipment_code),
    KEY idx_equipment_plant (plant_id),
    KEY idx_equipment_role (equipment_role),
    CONSTRAINT fk_equipment_plant FOREIGN KEY (plant_id) REFERENCES dim_plant (plant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备主数据';

-- 初始种子: 默认工厂 P01 下 19 台典型设备 (与 streaming/device_simulator.py DEVICE_FLEET 严格一致)
INSERT IGNORE INTO dim_equipment
    (equipment_id, plant_id, equipment_code, equipment_name, equipment_type, equipment_role, rated_power_kw, specs_json, status)
VALUES
    ('P01-W01-furnace',     'P01', 'W01-furnace',     '熔炼车间主电炉',       'furnace',     'process', NULL, '{"share": 0.55, "idle_frac": 0.08}', 'active'),
    ('P01-W01-drive',       'P01', 'W01-drive',       '熔炼车间驱动系统',     'drive',       'drive',   NULL, '{"share": 0.30, "idle_frac": 0.05}', 'active'),
    ('P01-W01-aux',         'P01', 'W01-aux',         '熔炼车间辅助设备',     'aux',         'aux',     NULL, '{"share": 0.15, "idle_frac": 0.12}', 'active'),
    ('P01-W02-mill',        'P01', 'W02-mill',        '轧制车间主轧机',       'mill',        'process', NULL, '{"share": 0.60, "idle_frac": 0.07}', 'active'),
    ('P01-W02-drive',       'P01', 'W02-drive',       '轧制车间传动驱动',     'drive',       'drive',   NULL, '{"share": 0.25, "idle_frac": 0.05}', 'active'),
    ('P01-W02-aux',         'P01', 'W02-aux',         '轧制车间辅助设备',     'aux',         'aux',     NULL, '{"share": 0.15, "idle_frac": 0.10}', 'active'),
    ('P01-W03-heater',      'P01', 'W03-heater',      '热处理车间加热炉',     'heater',      'process', NULL, '{"share": 0.70, "idle_frac": 0.10}', 'active'),
    ('P01-W03-fan',         'P01', 'W03-fan',         '热处理车间循环风机',   'fan',         'aux',     NULL, '{"share": 0.30, "idle_frac": 0.08}', 'active'),
    ('P01-W04-cnc',         'P01', 'W04-cnc',         '机加工车间数控机床组', 'cnc',         'process', NULL, '{"share": 0.65, "idle_frac": 0.06}', 'active'),
    ('P01-W04-compressor',  'P01', 'W04-compressor',  '机加工车间空压机',     'compressor',  'aux',     NULL, '{"share": 0.35, "idle_frac": 0.15}', 'active'),
    ('P01-W05-line',        'P01', 'W05-line',        '表面处理车间主处理线', 'line',        'process', NULL, '{"share": 0.58, "idle_frac": 0.09}', 'active'),
    ('P01-W05-pump',        'P01', 'W05-pump',        '表面处理车间循环泵组', 'pump',        'aux',     NULL, '{"share": 0.42, "idle_frac": 0.11}', 'active'),
    ('P01-W06-assembler',   'P01', 'W06-assembler',   '装配车间总装设备',     'assembler',   'process', NULL, '{"share": 0.62, "idle_frac": 0.07}', 'active'),
    ('P01-W06-light',       'P01', 'W06-light',       '装配车间照明与暖通',   'light',       'aux',     NULL, '{"share": 0.38, "idle_frac": 0.20}', 'active'),
    ('P01-W07-boiler-feed', 'P01', 'W07-boiler-feed', '动力站锅炉给水系统',   'boiler_feed', 'process', NULL, '{"share": 0.50, "idle_frac": 0.12}', 'active'),
    ('P01-W07-pump',        'P01', 'W07-pump',        '动力站主供水泵组',     'pump',        'aux',     NULL, '{"share": 0.30, "idle_frac": 0.10}', 'active'),
    ('P01-W07-control',     'P01', 'W07-control',     '动力站仪控系统',       'control',     'aux',     NULL, '{"share": 0.20, "idle_frac": 0.05}', 'active'),
    ('P01-W08-packer',      'P01', 'W08-packer',      '包装车间自动包装机',   'packer',      'process', NULL, '{"share": 0.70, "idle_frac": 0.08}', 'active'),
    ('P01-W08-conveyor',    'P01', 'W08-conveyor',    '包装车间输送驱动线',   'conveyor',    'drive',   NULL, '{"share": 0.30, "idle_frac": 0.06}', 'active');


-- -----------------------------------------------------------------------------
-- 5. 设备历史归属表 (SCD Type 2, 记录设备在车间/产线间的调拨轨迹)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rel_equipment_assignment (
    id             BIGINT       NOT NULL AUTO_INCREMENT,
    plant_id       VARCHAR(16)  NOT NULL COMMENT '所属工厂ID',
    equipment_id   VARCHAR(64)  NOT NULL COMMENT '设备ID',
    workshop_id    VARCHAR(32)  NOT NULL COMMENT '归属车间ID',
    line_id        VARCHAR(64)  NULL     COMMENT '归属产线ID(可选)',
    effective_from DATE         NOT NULL COMMENT '生效开始日期(含)',
    effective_to   DATE         NULL     COMMENT '生效结束日期(含, NULL表示当前有效)',
    is_active      TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否当前有效 1=是',
    change_reason  VARCHAR(255) NULL     COMMENT '调拨/变更原因',
    created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_eq_assign_start (equipment_id, effective_from),
    KEY idx_eq_assign_plant_ws (plant_id, workshop_id, is_active),
    KEY idx_eq_assign_effective (equipment_id, effective_from, effective_to),
    KEY idx_eq_assign_line (line_id),
    CONSTRAINT fk_eq_assign_plant     FOREIGN KEY (plant_id)     REFERENCES dim_plant (plant_id),
    CONSTRAINT fk_eq_assign_equipment FOREIGN KEY (equipment_id) REFERENCES dim_equipment (equipment_id),
    CONSTRAINT fk_eq_assign_line      FOREIGN KEY (line_id)      REFERENCES dim_line (line_id),
    CONSTRAINT chk_eq_assign_dates    CHECK (effective_to IS NULL OR effective_to >= effective_from)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备车间/产线历史归属表(SCD2)';

-- 初始种子: P01 下 19 台设备自 2024-01-01 起的生效归属
INSERT IGNORE INTO rel_equipment_assignment
    (plant_id, equipment_id, workshop_id, line_id, effective_from, effective_to, is_active, change_reason)
VALUES
    ('P01', 'P01-W01-furnace',     'P01-W01', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W01-drive',       'P01-W01', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W01-aux',         'P01-W01', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W02-mill',        'P01-W02', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W02-drive',       'P01-W02', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W02-aux',         'P01-W02', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W03-heater',      'P01-W03', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W03-fan',         'P01-W03', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W04-cnc',         'P01-W04', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W04-compressor',  'P01-W04', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W05-line',        'P01-W05', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W05-pump',        'P01-W05', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W06-assembler',   'P01-W06', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W06-light',       'P01-W06', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W07-boiler-feed', 'P01-W07', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W07-pump',        'P01-W07', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W07-control',     'P01-W07', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W08-packer',      'P01-W08', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet'),
    ('P01', 'P01-W08-conveyor',    'P01-W08', NULL, '2024-01-01', NULL, 1, 'initial_seed_device_fleet');


-- -----------------------------------------------------------------------------
-- 6. 计量表维表 (Level 6; 固化单位换算、倍率、计量方向与防重复累加规则)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_meter (
    meter_id               VARCHAR(64)   NOT NULL COMMENT '计量表稳定业务主键',
    plant_id               VARCHAR(16)   NOT NULL COMMENT '所属工厂ID',
    energy_code            VARCHAR(8)    NOT NULL COMMENT '计量能源品种编码',
    parent_meter_id        VARCHAR(64)   NULL     COMMENT '上级母表ID(树拓扑, 禁成环)',
    meter_code             VARCHAR(64)   NOT NULL COMMENT '厂内表计编码',
    meter_name             VARCHAR(128)  NOT NULL COMMENT '表计名称',
    meter_level            VARCHAR(16)   NOT NULL COMMENT '表计层级: plant/workshop/line/equipment',
    raw_unit               VARCHAR(16)   NOT NULL COMMENT '表计原始读数单位',
    canonical_unit         VARCHAR(16)   NOT NULL COMMENT '标准统计单位',
    unit_conversion_factor DECIMAL(16,6) NOT NULL DEFAULT 1.000000 COMMENT '原始单位转标准单位换算系数',
    multiplier             DECIMAL(16,6) NOT NULL DEFAULT 1.000000 COMMENT '综合倍率(CT*PT等)',
    flow_direction         VARCHAR(16)   NOT NULL DEFAULT 'consume' COMMENT '计量方向: consume/generate/export/net',
    is_submeter            TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '是否分表 1=是',
    include_in_plant_total TINYINT(1)    NOT NULL DEFAULT 1 COMMENT '是否计入全厂合计(分表必须为0防重复累加)',
    status                 VARCHAR(16)   NOT NULL DEFAULT 'active' COMMENT '状态: active/inactive/retired',
    created_at             DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (meter_id),
    UNIQUE KEY uk_plant_meter_code (plant_id, meter_code),
    KEY idx_meter_plant_energy (plant_id, energy_code),
    KEY idx_meter_parent (parent_meter_id),
    CONSTRAINT fk_meter_plant  FOREIGN KEY (plant_id)        REFERENCES dim_plant (plant_id),
    CONSTRAINT fk_meter_energy FOREIGN KEY (energy_code)     REFERENCES dim_energy_type (energy_code),
    CONSTRAINT fk_meter_parent FOREIGN KEY (parent_meter_id) REFERENCES dim_meter (meter_id),
    CONSTRAINT chk_meter_submeter_total   CHECK (NOT (is_submeter = 1 AND include_in_plant_total = 1)),
    CONSTRAINT chk_meter_positive_factors CHECK (unit_conversion_factor > 0 AND multiplier > 0),
    CONSTRAINT chk_meter_level            CHECK (meter_level IN ('plant', 'workshop', 'line', 'equipment')),
    CONSTRAINT chk_meter_flow_direction   CHECK (flow_direction IN ('consume', 'generate', 'export', 'net'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='计量表主数据';


-- -----------------------------------------------------------------------------
-- 7. 计量表与资产历史绑定表 (SCD Type 2)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rel_meter_asset (
    id               BIGINT       NOT NULL AUTO_INCREMENT,
    plant_id         VARCHAR(16)  NOT NULL COMMENT '所属工厂ID',
    meter_id         VARCHAR(64)  NOT NULL COMMENT '计量表ID',
    asset_type       VARCHAR(16)  NOT NULL COMMENT '资产类型: plant/workshop/line/equipment',
    asset_id         VARCHAR(64)  NOT NULL COMMENT '绑定资产主键',
    allocation_ratio DECIMAL(8,6) NOT NULL DEFAULT 1.000000 COMMENT '分摊比例(0, 1]',
    effective_from   DATE         NOT NULL COMMENT '生效开始日期(含)',
    effective_to     DATE         NULL     COMMENT '生效结束日期(含, NULL表示当前有效)',
    is_active        TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否当前有效 1=是',
    created_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_meter_asset_start (meter_id, asset_type, asset_id, effective_from),
    KEY idx_meter_asset_plant (plant_id, asset_type, asset_id),
    KEY idx_meter_asset_effective (meter_id, effective_from, effective_to),
    CONSTRAINT fk_meter_asset_plant FOREIGN KEY (plant_id) REFERENCES dim_plant (plant_id),
    CONSTRAINT fk_meter_asset_meter FOREIGN KEY (meter_id) REFERENCES dim_meter (meter_id),
    CONSTRAINT chk_meter_asset_ratio CHECK (allocation_ratio > 0 AND allocation_ratio <= 1.000000),
    CONSTRAINT chk_meter_asset_type  CHECK (asset_type IN ('plant', 'workshop', 'line', 'equipment')),
    CONSTRAINT chk_meter_asset_dates CHECK (effective_to IS NULL OR effective_to >= effective_from)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='计量表与资产历史绑定关系(SCD2)';


-- -----------------------------------------------------------------------------
-- 8. 工厂级能源折标煤/碳排因子版本表
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_energy_factor_version (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    plant_id        VARCHAR(16)   NOT NULL COMMENT '适用工厂ID',
    energy_code     VARCHAR(8)    NOT NULL COMMENT '能源品种编码',
    effective_from  DATE          NOT NULL COMMENT '生效开始日期(含)',
    effective_to    DATE          NULL     COMMENT '生效结束日期(含, NULL表示长期有效)',
    std_coal_factor DECIMAL(10,4) NOT NULL COMMENT '折标煤系数 kgce/单位',
    co2_factor      DECIMAL(10,4) NOT NULL COMMENT '碳排放因子 kgCO2/单位',
    reference_price DECIMAL(10,4) NOT NULL COMMENT '参考单价 元/单位',
    source_standard VARCHAR(128)  NULL     COMMENT '标准出处',
    PRIMARY KEY (id),
    UNIQUE KEY uk_factor_plant_energy_from (plant_id, energy_code, effective_from),
    KEY idx_factor_effective (plant_id, energy_code, effective_from, effective_to),
    CONSTRAINT fk_factor_plant  FOREIGN KEY (plant_id)    REFERENCES dim_plant (plant_id),
    CONSTRAINT fk_factor_energy FOREIGN KEY (energy_code) REFERENCES dim_energy_type (energy_code),
    CONSTRAINT chk_factor_dates CHECK (effective_to IS NULL OR effective_to >= effective_from)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工厂能源折标煤/碳排因子版本表';

INSERT IGNORE INTO dim_energy_factor_version
    (plant_id, energy_code, effective_from, effective_to, std_coal_factor, co2_factor, reference_price, source_standard)
SELECT
    'P01',
    energy_code,
    '2024-01-01',
    NULL,
    std_coal_factor,
    co2_factor,
    reference_price,
    'GB/T 2589-2020 & MEE Grid Baseline'
FROM dim_energy_type;


-- -----------------------------------------------------------------------------
-- 9. 计量表日度读数事实表 (meter_day 粒度, 严禁与车间总账重复叠加)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fact_meter_reading_daily (
    id                    BIGINT        NOT NULL AUTO_INCREMENT,
    plant_id              VARCHAR(16)   NOT NULL COMMENT '所属工厂ID',
    meter_id              VARCHAR(64)   NOT NULL COMMENT '计量表ID',
    record_date           DATE          NOT NULL COMMENT '业务日期',
    energy_code           VARCHAR(8)    NOT NULL COMMENT '能源品种编码',
    raw_reading_delta     DECIMAL(18,4) NOT NULL COMMENT '原始表底差值',
    multiplier_applied    DECIMAL(16,6) NOT NULL DEFAULT 1.000000 COMMENT '当日生效综合倍率',
    canonical_consumption DECIMAL(18,4) NOT NULL COMMENT '统一单位和倍率后的标准消耗量',
    canonical_unit        VARCHAR(16)   NOT NULL COMMENT '标准统计单位',
    flow_direction        VARCHAR(16)   NOT NULL DEFAULT 'consume' COMMENT '计量方向: consume/generate/export/net',
    peak_kw               DECIMAL(14,3) NULL     COMMENT '当日峰值功率(kW)',
    is_reliable_window    TINYINT(1)    NOT NULL DEFAULT 1 COMMENT '是否可靠计量窗口 1=是',
    quality_flag          VARCHAR(32)   NOT NULL DEFAULT 'ok' COMMENT '数据质量标记',
    updated_at            DATETIME      NULL     COMMENT '最后更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_meter_reading_daily (plant_id, meter_id, record_date),
    KEY idx_meter_reading_date (plant_id, record_date),
    KEY idx_meter_reading_energy (plant_id, energy_code, record_date),
    CONSTRAINT fk_meter_reading_plant  FOREIGN KEY (plant_id)    REFERENCES dim_plant (plant_id),
    CONSTRAINT fk_meter_reading_meter  FOREIGN KEY (meter_id)    REFERENCES dim_meter (meter_id),
    CONSTRAINT fk_meter_reading_date   FOREIGN KEY (record_date) REFERENCES dim_calendar (calendar_date),
    CONSTRAINT fk_meter_reading_energy FOREIGN KEY (energy_code) REFERENCES dim_energy_type (energy_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='计量表日度读数事实表(meter_day粒度, 禁止直接叠加至车间总账)';


-- -----------------------------------------------------------------------------
-- 10. 资产变更审计日志表
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS asset_audit_log (
    id           BIGINT       NOT NULL AUTO_INCREMENT,
    actor        VARCHAR(64)  NOT NULL COMMENT '操作者标识',
    action       VARCHAR(32)  NOT NULL COMMENT '操作类型: create/update/assign/bind/deactivate',
    entity_type  VARCHAR(32)  NOT NULL COMMENT '实体类型',
    entity_id    VARCHAR(64)  NOT NULL COMMENT '实体主键',
    plant_id     VARCHAR(16)  NULL     COMMENT '关联工厂ID',
    payload_json JSON         NULL     COMMENT '变更载荷JSON',
    created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '操作时间',
    PRIMARY KEY (id),
    KEY idx_audit_entity (entity_type, entity_id),
    KEY idx_audit_plant_time (plant_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='资产主数据与绑定变更审计日志';

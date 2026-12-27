-- =============================================================================
-- Migration 003: 多工厂事实表主键/外键升级与分析视图重建
-- MySQL 8.0+ / InnoDB / utf8mb4
--
-- 设计原则:
--   1. 完全兼容 MySQL 8.0 (不使用 ADD COLUMN IF NOT EXISTS / ADD INDEX IF NOT EXISTS)
--   2. 100% 幂等: 通过 information_schema + PREPARE/EXECUTE 仅执行缺失的 DDL
--   3. 无损在线升级: 完整保留现有事实表记录与 etl_watermark, 回填 plant_id='P01'
--      与 workshop_id='P01-<workshop_code>'
--   4. 单厂(P01)口径下 29 条分析查询结果与 Phase 1 基线逐字节一致
--   5. v_unit_energy_baseline / v_unit_energy_cusum 按 (plant_id, workshop_code)
--      严格独立分组拟合与分区计算, 杜绝跨厂数据泄漏
-- =============================================================================

-- 确保默认集团与默认工厂种子存在
INSERT IGNORE INTO dim_group (group_id, group_name, status)
VALUES ('G01', '默认能源集团', 'active');

INSERT IGNORE INTO dim_plant
    (plant_id, group_id, plant_code, plant_name, region, industry_type, timezone, status)
VALUES
    ('P01', 'G01', 'P01', '默认示范工厂', '华东', '离散制造', 'Asia/Shanghai', 'active');


-- =============================================================================
-- 1. 解除旧单厂外键约束 (fk_energy_ws / fk_prod_ws)
--    若 dim_workshop 尚未升级为 workshop_id 主键(如 --init 重建后), 临时解除子表外键
-- =============================================================================
SET @sql = (
    SELECT IF(
        EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND CONSTRAINT_NAME = 'fk_energy_ws'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE fact_energy_consumption DROP FOREIGN KEY fk_energy_ws',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_production'
              AND CONSTRAINT_NAME = 'fk_prod_ws'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE fact_production DROP FOREIGN KEY fk_prod_ws',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND CONSTRAINT_NAME = 'PRIMARY'
              AND COLUMN_NAME = 'workshop_id'
        )
        AND EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_line'
              AND CONSTRAINT_NAME = 'fk_line_workshop'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE dim_line DROP FOREIGN KEY fk_line_workshop',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND CONSTRAINT_NAME = 'PRIMARY'
              AND COLUMN_NAME = 'workshop_id'
        )
        AND EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'rel_equipment_assignment'
              AND CONSTRAINT_NAME = 'fk_eq_assign_ws'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE rel_equipment_assignment DROP FOREIGN KEY fk_eq_assign_ws',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;


-- =============================================================================
-- 2. 升级 dim_workshop 支持多工厂同 workshop_code
-- =============================================================================
SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND COLUMN_NAME = 'plant_id'
        ),
        'ALTER TABLE dim_workshop ADD COLUMN plant_id VARCHAR(16) NOT NULL DEFAULT ''P01'' COMMENT ''所属工厂ID'' FIRST',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND COLUMN_NAME = 'workshop_id'
        ),
        'ALTER TABLE dim_workshop ADD COLUMN workshop_id VARCHAR(32) NOT NULL DEFAULT '''' COMMENT ''车间稳定业务主键'' FIRST',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND COLUMN_NAME = 'status'
        ),
        'ALTER TABLE dim_workshop ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT ''active'' COMMENT ''状态: active/inactive''',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

UPDATE dim_workshop
SET plant_id = 'P01'
WHERE plant_id IS NULL OR plant_id = '';

UPDATE dim_workshop
SET workshop_id = CONCAT(plant_id, '-', workshop_code)
WHERE workshop_id IS NULL OR workshop_id = '';

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND CONSTRAINT_NAME = 'PRIMARY'
              AND COLUMN_NAME = 'workshop_id'
        ),
        'ALTER TABLE dim_workshop DROP PRIMARY KEY, ADD PRIMARY KEY (workshop_id)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND INDEX_NAME = 'uk_plant_workshop_code'
        ),
        'ALTER TABLE dim_workshop ADD UNIQUE KEY uk_plant_workshop_code (plant_id, workshop_code)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND INDEX_NAME = 'idx_ws_code'
        ),
        'ALTER TABLE dim_workshop ADD KEY idx_ws_code (workshop_code)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_workshop'
              AND CONSTRAINT_NAME = 'fk_workshop_plant'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE dim_workshop ADD CONSTRAINT fk_workshop_plant FOREIGN KEY (plant_id) REFERENCES dim_plant (plant_id)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;


-- =============================================================================
-- 3. 补齐 dim_line / rel_equipment_assignment 指向 dim_workshop(workshop_id) 的外键
-- =============================================================================
SET @sql = (
    SELECT IF(
        EXISTS(
            SELECT 1 FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_line'
        )
        AND NOT EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'dim_line'
              AND CONSTRAINT_NAME = 'fk_line_workshop'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE dim_line ADD CONSTRAINT fk_line_workshop FOREIGN KEY (workshop_id) REFERENCES dim_workshop (workshop_id)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        EXISTS(
            SELECT 1 FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'rel_equipment_assignment'
        )
        AND NOT EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'rel_equipment_assignment'
              AND CONSTRAINT_NAME = 'fk_eq_assign_ws'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE rel_equipment_assignment ADD CONSTRAINT fk_eq_assign_ws FOREIGN KEY (workshop_id) REFERENCES dim_workshop (workshop_id)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;


-- =============================================================================
-- 4. 升级 fact_energy_consumption 支持多工厂隔离
-- =============================================================================
SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND COLUMN_NAME = 'plant_id'
        ),
        'ALTER TABLE fact_energy_consumption ADD COLUMN plant_id VARCHAR(16) NOT NULL DEFAULT ''P01'' COMMENT ''所属工厂ID'' AFTER id',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND COLUMN_NAME = 'workshop_id'
        ),
        'ALTER TABLE fact_energy_consumption ADD COLUMN workshop_id VARCHAR(32) NULL COMMENT ''车间稳定业务主键'' AFTER workshop_code',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

UPDATE fact_energy_consumption
SET plant_id = 'P01'
WHERE plant_id IS NULL OR plant_id = '';

UPDATE fact_energy_consumption
SET workshop_id = CONCAT(plant_id, '-', workshop_code)
WHERE workshop_id IS NULL OR workshop_id = '';

SET @sql = (
    SELECT IF(
        EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND INDEX_NAME = 'uk_date_ws_energy'
        ),
        'ALTER TABLE fact_energy_consumption DROP INDEX uk_date_ws_energy',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND INDEX_NAME = 'uk_plant_date_ws_energy'
        ),
        'ALTER TABLE fact_energy_consumption ADD UNIQUE KEY uk_plant_date_ws_energy (plant_id, record_date, workshop_code, energy_code)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND INDEX_NAME = 'idx_plant_date'
        ),
        'ALTER TABLE fact_energy_consumption ADD KEY idx_plant_date (plant_id, record_date)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND INDEX_NAME = 'idx_plant_updated_at'
        ),
        'ALTER TABLE fact_energy_consumption ADD KEY idx_plant_updated_at (plant_id, updated_at)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND INDEX_NAME = 'idx_energy_plant_ws'
        ),
        'ALTER TABLE fact_energy_consumption ADD KEY idx_energy_plant_ws (plant_id, workshop_code)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_energy_consumption'
              AND CONSTRAINT_NAME = 'fk_energy_plant_ws'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE fact_energy_consumption ADD CONSTRAINT fk_energy_plant_ws FOREIGN KEY (plant_id, workshop_code) REFERENCES dim_workshop (plant_id, workshop_code)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;


-- =============================================================================
-- 5. 升级 fact_production 支持多工厂主键与复合外键
-- =============================================================================
SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_production'
              AND COLUMN_NAME = 'plant_id'
        ),
        'ALTER TABLE fact_production ADD COLUMN plant_id VARCHAR(16) NOT NULL DEFAULT ''P01'' COMMENT ''所属工厂ID'' FIRST',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_production'
              AND COLUMN_NAME = 'workshop_id'
        ),
        'ALTER TABLE fact_production ADD COLUMN workshop_id VARCHAR(32) NULL COMMENT ''车间稳定业务主键'' AFTER workshop_code',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

UPDATE fact_production
SET plant_id = 'P01'
WHERE plant_id IS NULL OR plant_id = '';

UPDATE fact_production
SET workshop_id = CONCAT(plant_id, '-', workshop_code)
WHERE workshop_id IS NULL OR workshop_id = '';

-- 先为 fk_prod_date(record_date) 建立独立索引, 再切换 PRIMARY KEY (避免 MySQL Error 1553)
SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_production'
              AND INDEX_NAME = 'idx_prod_date'
        ),
        'ALTER TABLE fact_production ADD KEY idx_prod_date (record_date)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_production'
              AND INDEX_NAME = 'idx_prod_plant_ws'
        ),
        'ALTER TABLE fact_production ADD KEY idx_prod_plant_ws (plant_id, workshop_code)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_production'
              AND CONSTRAINT_NAME = 'PRIMARY'
              AND COLUMN_NAME = 'plant_id'
        ),
        'ALTER TABLE fact_production DROP PRIMARY KEY, ADD PRIMARY KEY (plant_id, record_date, workshop_code)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql = (
    SELECT IF(
        NOT EXISTS(
            SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'fact_production'
              AND CONSTRAINT_NAME = 'fk_prod_plant_ws'
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        ),
        'ALTER TABLE fact_production ADD CONSTRAINT fk_prod_plant_ws FOREIGN KEY (plant_id, workshop_code) REFERENCES dim_workshop (plant_id, workshop_code)',
        'DO 0'
    )
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;


-- =============================================================================
-- 6. 重建 5 个核心分析视图 (全量携带 plant_id / workshop_id 并严格按工厂隔离)
-- =============================================================================

CREATE OR REPLACE VIEW v_energy_enriched AS
SELECT
    f.plant_id,
    COALESCE(f.workshop_id, w.workshop_id) AS workshop_id,
    f.record_date,
    c.year,
    c.quarter,
    c.month,
    c.`year_month`,
    c.is_weekend,
    c.is_holiday,
    c.holiday_name,
    f.workshop_code,
    w.workshop_name,
    w.process_type,
    w.is_continuous,
    f.energy_code,
    e.energy_name,
    e.reference_price,
    f.consumption,
    f.unit,
    f.unit_price,
    f.cost,
    f.record_status,
    f.is_production_day,
    f.avg_temperature,
    ROUND(f.consumption * e.std_coal_factor, 3) AS std_coal_kgce,
    ROUND(f.consumption * e.co2_factor,      3) AS co2_kg
FROM fact_energy_consumption f
JOIN dim_workshop    w ON w.plant_id = f.plant_id AND w.workshop_code = f.workshop_code
JOIN dim_energy_type e ON e.energy_code   = f.energy_code
JOIN dim_calendar    c ON c.calendar_date = f.record_date
WHERE f.is_deleted = 0;


CREATE OR REPLACE VIEW v_daily_workshop AS
SELECT
    plant_id,
    record_date,
    `year_month`,
    workshop_code,
    workshop_id,
    workshop_name,
    process_type,
    ROUND(SUM(std_coal_kgce) / 1000, 4) AS tce,
    ROUND(SUM(co2_kg) / 1000, 3)        AS co2_t,
    ROUND(SUM(cost), 2)                 AS cost_yuan,
    MAX(CASE WHEN is_production_day = 0 THEN 1 ELSE 0 END) AS has_shutdown,
    AVG(avg_temperature)                AS avg_temperature
FROM v_energy_enriched
GROUP BY plant_id, record_date, `year_month`, workshop_code, workshop_id, workshop_name, process_type;


CREATE OR REPLACE VIEW v_monthly_workshop AS
SELECT
    d.plant_id,
    d.`year_month`,
    d.workshop_code,
    d.workshop_id,
    d.workshop_name,
    d.process_type,
    w.output_unit,
    ROUND(SUM(d.tce), 4)        AS tce,
    ROUND(SUM(d.co2_t), 3)      AS co2_t,
    ROUND(SUM(d.cost_yuan), 2)  AS cost_yuan,
    ROUND(SUM(p.output_qty), 3) AS output_qty,
    CASE WHEN SUM(p.output_qty) > 0
         THEN ROUND(SUM(d.tce) * 1000 / SUM(p.output_qty), 5)
    END AS unit_energy_kgce,
    CASE WHEN SUM(p.output_qty) > 0
         THEN ROUND(SUM(d.cost_yuan) / SUM(p.output_qty), 4)
    END AS unit_cost_yuan
FROM v_daily_workshop d
JOIN dim_workshop w
  ON w.plant_id = d.plant_id AND w.workshop_code = d.workshop_code
LEFT JOIN fact_production p
       ON p.plant_id = d.plant_id
      AND p.record_date = d.record_date
      AND p.workshop_code = d.workshop_code
GROUP BY d.plant_id, d.`year_month`, d.workshop_code, d.workshop_id, d.workshop_name, d.process_type, w.output_unit;


CREATE OR REPLACE VIEW v_unit_energy_baseline AS
WITH d AS (
    SELECT
        v.plant_id, v.workshop_id, v.record_date, v.workshop_code, v.workshop_name,
        v.tce, p.output_qty,
        v.tce * 1000 / NULLIF(p.output_qty, 0) AS ue,
        1.0 / p.output_qty                     AS x,
        SIN(2 * PI() * DAYOFYEAR(v.record_date) / 365.0) AS s,
        COS(2 * PI() * DAYOFYEAR(v.record_date) / 365.0) AS c
    FROM v_daily_workshop v
    JOIN fact_production p
      ON p.plant_id = v.plant_id
     AND p.record_date = v.record_date
     AND p.workshop_code = v.workshop_code
    JOIN dim_workshop w
      ON w.plant_id = v.plant_id
     AND w.workshop_code = v.workshop_code
    WHERE p.output_qty > 0 AND w.process_type <> '公用工程'
),
mom AS (
    SELECT plant_id, workshop_code, COUNT(*) AS n,
           SUM(x) AS sx, SUM(x*x) AS sxx, SUM(ue) AS sy, SUM(x*ue) AS sxy,
           SUM(s) AS ss, SUM(c) AS sc,
           SUM(s*s) AS sss, SUM(c*c) AS scc, SUM(s*c) AS ssc,
           SUM(s*ue) AS ssy, SUM(c*ue) AS scy
    FROM d GROUP BY plant_id, workshop_code
),
bh AS (
    SELECT plant_id, workshop_code, n, sx, sxx, sy, ss, sc, ssy, scy,
        CASE WHEN n*sxx - sx*sx > 0 THEN (n*sxy - sx*sy) / (n*sxx - sx*sx) END AS b,
        CASE WHEN (n*sss-ss*ss)*(n*scc-sc*sc) - POW(n*ssc-ss*sc,2) > 0
             THEN ((n*ssy-ss*sy)*(n*scc-sc*sc) - (n*scy-sc*sy)*(n*ssc-ss*sc))
                  / ((n*sss-ss*ss)*(n*scc-sc*sc) - POW(n*ssc-ss*sc,2)) END AS g,
        CASE WHEN (n*sss-ss*ss)*(n*scc-sc*sc) - POW(n*ssc-ss*sc,2) > 0
             THEN ((n*scy-sc*sy)*(n*sss-ss*ss) - (n*ssy-ss*sy)*(n*ssc-ss*sc))
                  / ((n*sss-ss*ss)*(n*scc-sc*sc) - POW(n*ssc-ss*sc,2)) END AS h
    FROM mom
),
coef AS (
    SELECT plant_id, workshop_code, b, g, h,
           sy/n - b*(sx/n) - g*(ss/n) - h*(sc/n) AS a
    FROM bh
),
pred AS (
    SELECT d.*, k.a + k.b*d.x + k.g*d.s + k.h*d.c AS yhat
    FROM d
    JOIN coef k ON k.plant_id = d.plant_id AND k.workshop_code = d.workshop_code
),
resid AS (
    SELECT plant_id, workshop_id, record_date, workshop_code, workshop_name, output_qty, ue, yhat,
           ue - yhat AS r
    FROM pred
),
prof AS (
    SELECT plant_id, workshop_code, MONTH(record_date) AS mth, AVG(r) AS mr
    FROM resid GROUP BY plant_id, workshop_code, MONTH(record_date)
),
white AS (
    SELECT e.*, e.r - pf.mr AS w
    FROM resid e
    JOIN prof pf ON pf.plant_id = e.plant_id
                AND pf.workshop_code = e.workshop_code
                AND pf.mth = MONTH(e.record_date)
),
stat AS (
    SELECT plant_id, workshop_code,
           AVG(r)  AS mu_r,
           SQRT(GREATEST(SUM(r*r)  - POW(SUM(r),  2)/COUNT(*), 0) / NULLIF(COUNT(*)-1, 0)) AS sd_r,
           AVG(w)  AS mu_w,
           SQRT(GREATEST(SUM(w*w)  - POW(SUM(w),  2)/COUNT(*), 0) / NULLIF(COUNT(*)-1, 0)) AS sd_w,
           AVG(ue) AS mu_u,
           SQRT(GREATEST(SUM(ue*ue)- POW(SUM(ue), 2)/COUNT(*), 0) / NULLIF(COUNT(*)-1, 0)) AS sd_u
    FROM white GROUP BY plant_id, workshop_code
)
SELECT
    e.plant_id, e.workshop_id, e.record_date, e.workshop_code, e.workshop_name,
    e.output_qty, e.ue, e.yhat, e.r,
    st.mu_r, st.sd_r,
    (e.r  - st.mu_r) / NULLIF(st.sd_r, 0) AS z_r,
    e.w, st.mu_w, st.sd_w,
    (e.w  - st.mu_w) / NULLIF(st.sd_w, 0) AS z_w,
    st.mu_u, st.sd_u,
    (e.ue - st.mu_u) / NULLIF(st.sd_u, 0) AS z_u
FROM white e
JOIN stat st ON st.plant_id = e.plant_id AND st.workshop_code = e.workshop_code;


CREATE OR REPLACE VIEW v_unit_energy_cusum AS
WITH z AS (
    SELECT plant_id, workshop_id, record_date, workshop_code, workshop_name, z_r, z_w,
           z_r - 0.5 AS cr_hi,  -z_r - 0.5 AS cr_lo,
           z_w - 0.5 AS cw_hi,  -z_w - 0.5 AS cw_lo
    FROM v_unit_energy_baseline
),
cum AS (
    SELECT plant_id, workshop_id, record_date, workshop_code, workshop_name, z_r, z_w,
           SUM(cr_hi) OVER w AS Cr_hi, SUM(cr_lo) OVER w AS Cr_lo,
           SUM(cw_hi) OVER w AS Cw_hi, SUM(cw_lo) OVER w AS Cw_lo
    FROM z
    WINDOW w AS (PARTITION BY plant_id, workshop_code ORDER BY record_date
                 ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
),
s AS (
    SELECT plant_id, workshop_id, record_date, workshop_code, workshop_name, z_r, z_w,
           Cr_hi - LEAST(0.0, MIN(Cr_hi) OVER w) AS s_hi_raw,
           Cr_lo - LEAST(0.0, MIN(Cr_lo) OVER w) AS s_lo_raw,
           Cw_hi - LEAST(0.0, MIN(Cw_hi) OVER w) AS s_hi,
           Cw_lo - LEAST(0.0, MIN(Cw_lo) OVER w) AS s_lo
    FROM cum
    WINDOW w AS (PARTITION BY plant_id, workshop_code ORDER BY record_date
                 ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
),
lim AS (SELECT 9.9 AS h)
SELECT
    s.plant_id, s.workshop_id, s.record_date, s.workshop_code, s.workshop_name, s.z_r, s.z_w,
    ROUND(s.s_hi_raw, 4) AS s_hi_raw, ROUND(s.s_lo_raw, 4) AS s_lo_raw,
    ROUND(s.s_hi,     4) AS s_hi,     ROUND(s.s_lo,     4) AS s_lo,
    l.h AS h,
    CASE WHEN GREATEST(s.s_hi, s.s_lo) > l.h THEN 1 ELSE 0 END AS is_alarm,
    CASE WHEN s.s_hi > l.h THEN '偏高'
         WHEN s.s_lo > l.h THEN '偏低' END                      AS alarm_side
FROM s CROSS JOIN lim l;


-- =============================================================================
-- 7. 新增当前有效归属与当前有效表计绑定便捷视图 (仅限当前态展示, 历史回溯请按区间关联)
-- =============================================================================

CREATE OR REPLACE VIEW v_current_equipment_assignment AS
SELECT
    a.id,
    a.plant_id,
    a.equipment_id,
    e.equipment_code,
    e.equipment_name,
    e.equipment_type,
    e.equipment_role,
    e.rated_power_kw,
    a.workshop_id,
    w.workshop_code,
    w.workshop_name,
    a.line_id,
    l.line_code,
    l.line_name,
    a.effective_from,
    a.effective_to,
    a.is_active,
    a.change_reason,
    a.created_at
FROM rel_equipment_assignment a
JOIN dim_equipment e ON e.equipment_id = a.equipment_id
JOIN dim_workshop  w ON w.workshop_id  = a.workshop_id
LEFT JOIN dim_line l ON l.line_id      = a.line_id
WHERE a.is_active = 1 AND a.effective_to IS NULL;


CREATE OR REPLACE VIEW v_current_meter_binding AS
SELECT
    b.id,
    b.plant_id,
    b.meter_id,
    m.meter_code,
    m.meter_name,
    m.energy_code,
    m.meter_level,
    m.is_submeter,
    m.include_in_plant_total,
    m.flow_direction,
    b.asset_type,
    b.asset_id,
    b.allocation_ratio,
    b.effective_from,
    b.effective_to,
    b.is_active,
    b.created_at
FROM rel_meter_asset b
JOIN dim_meter m ON m.meter_id = b.meter_id
WHERE b.is_active = 1 AND b.effective_to IS NULL;

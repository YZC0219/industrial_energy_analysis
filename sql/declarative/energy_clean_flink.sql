-- 工业能耗 CSV 的 Flink 行级清洗（批模式重放，当作有界数据流）。
-- 做：日期解析、别名回填、非法键剔除、业务键留最新一行、负值取绝对值、单位归一。
-- 不做：离群置空、分组中位数、费用重算、产量中位数、日期维表。
-- 这几步依赖全表分位数。切成窗口再算会和全量清洗得出两个事实表，
-- 所以统计清洗留在 energy_clean_duckdb.sql / energy_clean_spark.sql。
--
-- 现有告警与质量路由在 streaming/flink/，它们假定编码已经合法。
-- 本作业应排在那些作业前面。
--
-- 提交（Flink 1.20，把路径换成本机文件）：
--   sql-client.sh -f sql/declarative/energy_clean_flink.sql
-- 若要写入 Kafka，把 cleaned_rows 的 connector 改成 kafka，
-- topic 用 energy-cleaned-rows，不要直接覆盖 energy-events。

SET 'execution.runtime-mode' = 'batch';
SET 'parallelism.default' = '1';

CREATE TEMPORARY VIEW workshop_alias AS
SELECT * FROM (VALUES
  ('熔炼车间', 'W01'), ('熔炼', 'W01'),
  ('轧制车间', 'W02'), ('轧制', 'W02'),
  ('热处理车间', 'W03'), ('热处理', 'W03'),
  ('机加工车间', 'W04'), ('机加工', 'W04'), ('机加车间', 'W04'),
  ('表面处理车间', 'W05'), ('表面处理', 'W05'), ('表处车间', 'W05'),
  ('装配车间', 'W06'), ('装配', 'W06'), ('总装车间', 'W06'),
  ('动力站', 'W07'), ('动力车间', 'W07'),
  ('包装车间', 'W08'), ('包装', 'W08')
) AS t(name, code);

CREATE TEMPORARY VIEW energy_alias AS
SELECT * FROM (VALUES
  ('电力', 'E01'), ('电', 'E01'), ('外购电', 'E01'), ('电力度', 'E01'),
  ('天然气', 'E02'), ('天燃气', 'E02'),
  ('蒸汽', 'E03'), ('蒸气', 'E03'),
  ('工业水', 'E04'), ('自来水', 'E04'), ('新水', 'E04'),
  ('压缩空气', 'E05'), ('压缩风', 'E05'),
  ('柴油', 'E06'), ('0#柴油', 'E06')
) AS t(name, code);

CREATE TEMPORARY VIEW canonical_unit AS
SELECT * FROM (VALUES
  ('E01', 'kWh'), ('E02', 'm³'), ('E03', 't'),
  ('E04', 'm³'), ('E05', 'm³'), ('E06', 'kg')
) AS t(code, unit);

CREATE TABLE raw_energy_file (
    record_date STRING,
    workshop_code STRING,
    workshop_name STRING,
    energy_code STRING,
    energy_name STRING,
    consumption STRING,
    unit STRING,
    unit_price STRING,
    cost STRING,
    output_qty STRING,
    output_unit STRING,
    avg_temperature STRING,
    record_status STRING,
    data_source STRING,
    updated_at STRING
) WITH (
    'connector' = 'filesystem',
    'path' = '__RAW_CSV__',
    'format' = 'csv',
    'csv.ignore-parse-errors' = 'true'
);

CREATE TABLE cleaned_rows (
    record_date STRING,
    workshop_code STRING,
    energy_code STRING,
    consumption DOUBLE,
    unit STRING,
    unit_price DOUBLE,
    cost DOUBLE,
    record_status STRING,
    output_qty DOUBLE,
    output_unit STRING,
    is_production_day INT,
    updated_at STRING
) WITH (
    'connector' = 'filesystem',
    'path' = '__OUT_DIR__',
    'format' = 'csv'
);

INSERT INTO cleaned_rows
SELECT
    record_date, workshop_code, energy_code, consumption, unit, unit_price, cost,
    record_status, output_qty, output_unit, is_production_day, updated_at
FROM (
    SELECT
        *,
        ROW_NUMBER() OVER (
            PARTITION BY record_date, workshop_code, energy_code
            ORDER BY updated_at DESC NULLS LAST
        ) AS rn
    FROM (
        SELECT
            DATE_FORMAT(parsed_date, 'yyyy-MM-dd') AS record_date,
            workshop_code,
            energy_code,
            CASE WHEN consumption < 0 THEN -consumption ELSE consumption END AS consumption,
            COALESCE(cu.unit, unit_raw) AS unit,
            unit_price,
            cost,
            record_status,
            output_qty,
            output_unit,
            CASE WHEN record_status = '停产' THEN 0 ELSE 1 END AS is_production_day,
            updated_at
        FROM (
            SELECT
                CASE
                    WHEN record_date RLIKE '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                        THEN CAST(record_date AS DATE)
                    WHEN record_date RLIKE '^[0-9]{4}/[0-9]{2}/[0-9]{2}$'
                        THEN CAST(REPLACE(record_date, '/', '-') AS DATE)
                    WHEN record_date RLIKE '^[0-9]{4}\\.[0-9]{2}\\.[0-9]{2}$'
                        THEN CAST(REPLACE(record_date, '.', '-') AS DATE)
                    WHEN record_date RLIKE '^[0-9]{4}年[0-9]{2}月[0-9]{2}日$'
                        THEN CAST(REPLACE(REPLACE(REPLACE(record_date, '年', '-'), '月', '-'), '日', '') AS DATE)
                    WHEN record_date RLIKE '^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}$'
                        THEN CAST(SUBSTRING(record_date, 1, 10) AS DATE)
                    WHEN record_date RLIKE '^[0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}$'
                        THEN CAST(REPLACE(SUBSTRING(record_date, 1, 10), '/', '-') AS DATE)
                    ELSE CAST(NULL AS DATE)
                END AS parsed_date,
                CASE
                    WHEN workshop_code IN (SELECT code FROM workshop_alias) THEN workshop_code
                    ELSE wa.code
                END AS workshop_code,
                CASE
                    WHEN energy_code IN (SELECT code FROM energy_alias) THEN energy_code
                    ELSE ea.code
                END AS energy_code,
                TRY_CAST(consumption AS DOUBLE) AS consumption,
                unit AS unit_raw,
                TRY_CAST(unit_price AS DOUBLE) AS unit_price,
                TRY_CAST(cost AS DOUBLE) AS cost,
                TRY_CAST(output_qty AS DOUBLE) AS output_qty,
                output_unit,
                record_status,
                updated_at
            FROM (
                SELECT
                    NULLIF(TRIM(record_date), '') AS record_date,
                    NULLIF(TRIM(workshop_code), '') AS workshop_code,
                    NULLIF(TRIM(workshop_name), '') AS workshop_name,
                    NULLIF(TRIM(energy_code), '') AS energy_code,
                    NULLIF(TRIM(energy_name), '') AS energy_name,
                    consumption,
                    NULLIF(TRIM(unit), '') AS unit,
                    unit_price,
                    cost,
                    output_qty,
                    output_unit,
                    NULLIF(TRIM(record_status), '') AS record_status,
                    NULLIF(TRIM(updated_at), '') AS updated_at
                FROM raw_energy_file
                WHERE record_date <> 'record_date'
            ) text_rows
            LEFT JOIN workshop_alias wa ON wa.name = text_rows.workshop_name
            LEFT JOIN energy_alias ea ON ea.name = text_rows.energy_name
        ) mapped
        LEFT JOIN canonical_unit cu ON cu.code = mapped.energy_code
        WHERE parsed_date IS NOT NULL
          AND workshop_code IS NOT NULL
          AND energy_code IS NOT NULL
    ) usable
) deduped
WHERE rn = 1;

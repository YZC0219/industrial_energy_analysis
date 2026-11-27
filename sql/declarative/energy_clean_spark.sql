-- 工业能耗原始 CSV 的 Spark SQL 清洗。
-- 步骤和线性分位数公式与 sql/declarative/energy_clean_duckdb.sql 相同。
-- 目标集群：Spark 3.5.1，spark://192.168.21.131:7077。
--
-- 跑之前把 __RAW_CSV__、__OUT_DIR__ 换成虚拟机上的绝对 file:// 路径，并先建好输出目录。
-- 单个小 CSV 必须落在一个分区里，src_row 才跟文件顺序一致：
--   source /home/yzc/energy-cluster-20261103/env.sh
--   spark-sql --master spark://192.168.21.131:7077 -f energy_clean_spark.sql
--
-- 离群置空、中位数和银行家舍入都在这条 SQL 里。验收标准是与 DuckDB 三份产物逐行一致。

SET spark.sql.ansi.enabled = false;
SET spark.sql.files.maxPartitionBytes = 268435456;

CREATE OR REPLACE TEMPORARY FUNCTION round_half_even(x DOUBLE, d INT)
RETURNS DOUBLE
RETURN CASE
  WHEN x IS NULL THEN NULL
  ELSE sign(x) * (
    CASE
      WHEN (abs(x) * pow(10, d) - floor(abs(x) * pow(10, d))) > 0.5
        THEN floor(abs(x) * pow(10, d)) + 1
      WHEN (abs(x) * pow(10, d) - floor(abs(x) * pow(10, d))) < 0.5
        THEN floor(abs(x) * pow(10, d))
      WHEN CAST(floor(abs(x) * pow(10, d)) AS BIGINT) % 2 = 0
        THEN floor(abs(x) * pow(10, d))
      ELSE floor(abs(x) * pow(10, d)) + 1
    END
  ) / pow(10, d)
END;

CREATE OR REPLACE TEMP VIEW workshop_alias AS
SELECT * FROM VALUES
  ('熔炼车间', 'W01'), ('熔炼', 'W01'),
  ('轧制车间', 'W02'), ('轧制', 'W02'),
  ('热处理车间', 'W03'), ('热处理', 'W03'),
  ('机加工车间', 'W04'), ('机加工', 'W04'), ('机加车间', 'W04'),
  ('表面处理车间', 'W05'), ('表面处理', 'W05'), ('表处车间', 'W05'),
  ('装配车间', 'W06'), ('装配', 'W06'), ('总装车间', 'W06'),
  ('动力站', 'W07'), ('动力车间', 'W07'),
  ('包装车间', 'W08'), ('包装', 'W08')
AS t(name, code);

CREATE OR REPLACE TEMP VIEW energy_alias AS
SELECT * FROM VALUES
  ('电力', 'E01'), ('电', 'E01'), ('外购电', 'E01'), ('电力度', 'E01'),
  ('天然气', 'E02'), ('天燃气', 'E02'),
  ('蒸汽', 'E03'), ('蒸气', 'E03'),
  ('工业水', 'E04'), ('自来水', 'E04'), ('新水', 'E04'),
  ('压缩空气', 'E05'), ('压缩风', 'E05'),
  ('柴油', 'E06'), ('0#柴油', 'E06')
AS t(name, code);

CREATE OR REPLACE TEMP VIEW canonical_unit AS
SELECT * FROM VALUES
  ('E01', 'kWh'), ('E02', 'm³'), ('E03', 't'),
  ('E04', 'm³'), ('E05', 'm³'), ('E06', 'kg')
AS t(code, unit);

CREATE OR REPLACE TEMP VIEW holiday_range AS
SELECT * FROM VALUES
  (DATE '2024-01-01', DATE '2024-01-01', '元旦'),
  (DATE '2024-02-10', DATE '2024-02-17', '春节'),
  (DATE '2024-04-04', DATE '2024-04-06', '清明节'),
  (DATE '2024-05-01', DATE '2024-05-05', '劳动节'),
  (DATE '2024-06-08', DATE '2024-06-10', '端午节'),
  (DATE '2024-09-15', DATE '2024-09-17', '中秋节'),
  (DATE '2024-10-01', DATE '2024-10-07', '国庆节'),
  (DATE '2025-01-01', DATE '2025-01-01', '元旦'),
  (DATE '2025-01-28', DATE '2025-02-04', '春节'),
  (DATE '2025-04-04', DATE '2025-04-06', '清明节'),
  (DATE '2025-05-01', DATE '2025-05-05', '劳动节'),
  (DATE '2025-05-31', DATE '2025-06-02', '端午节'),
  (DATE '2025-10-01', DATE '2025-10-08', '国庆节/中秋节')
AS t(start_date, end_date, holiday_name);

CREATE OR REPLACE TEMP VIEW raw_csv
USING csv
OPTIONS (
  path '__RAW_CSV__',
  header 'true',
  inferSchema 'false',
  encoding 'UTF-8'
);

CREATE OR REPLACE TEMP VIEW raw_rows AS
SELECT row_number() OVER (ORDER BY monotonically_increasing_id()) AS src_row, *
FROM raw_csv;

CREATE OR REPLACE TEMP VIEW normed AS
SELECT
  src_row,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(record_date, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS record_date,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(workshop_code, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS workshop_code,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(workshop_name, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS workshop_name,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(energy_code, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS energy_code,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(energy_name, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS energy_name,
  consumption, unit_price, cost, output_qty, output_unit, avg_temperature,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(unit, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS unit,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(record_status, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS record_status,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(data_source, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS data_source,
  NULLIF(TRIM(REPLACE(REPLACE(REPLACE(updated_at, chr(12288), ''), chr(65279), ''), chr(8203), '')), '') AS updated_at
FROM raw_rows;

CREATE OR REPLACE TEMP VIEW resolved AS
SELECT
  n.src_row,
  to_date(COALESCE(
    try_to_timestamp(n.record_date, 'yyyy-MM-dd'),
    try_to_timestamp(n.record_date, 'yyyy/MM/dd'),
    try_to_timestamp(n.record_date, 'yyyy.MM.dd'),
    try_to_timestamp(n.record_date, 'yyyy年MM月dd日'),
    try_to_timestamp(n.record_date, 'yyyy-MM-dd HH:mm:ss'),
    try_to_timestamp(n.record_date, 'yyyy/MM/dd HH:mm:ss')
  )) AS record_date,
  CASE
    WHEN n.workshop_code IN (SELECT code FROM workshop_alias) THEN n.workshop_code
    ELSE wa.code
  END AS workshop_code,
  CASE
    WHEN n.energy_code IN (SELECT code FROM energy_alias) THEN n.energy_code
    ELSE ea.code
  END AS energy_code,
  TRY_CAST(n.consumption AS DOUBLE) AS consumption,
  n.unit AS unit_raw,
  TRY_CAST(n.unit_price AS DOUBLE) AS unit_price,
  TRY_CAST(n.cost AS DOUBLE) AS cost,
  TRY_CAST(n.output_qty AS DOUBLE) AS output_qty,
  n.output_unit,
  TRY_CAST(n.avg_temperature AS DOUBLE) AS avg_temperature,
  n.record_status,
  n.data_source,
  try_to_timestamp(n.updated_at, 'yyyy-MM-dd HH:mm:ss') AS updated_at
FROM normed n
LEFT JOIN workshop_alias wa ON wa.name = n.workshop_name
LEFT JOIN energy_alias ea ON ea.name = n.energy_name;

CREATE OR REPLACE TEMP VIEW coded AS
SELECT
  r.src_row, r.record_date, r.workshop_code, r.energy_code, r.consumption,
  COALESCE(cu.unit, r.unit_raw) AS unit,
  r.unit_price, r.cost, r.output_qty, r.output_unit, r.avg_temperature,
  r.record_status, r.data_source, r.updated_at
FROM resolved r
LEFT JOIN canonical_unit cu ON cu.code = r.energy_code;

CREATE OR REPLACE TEMP VIEW usable AS
SELECT *, date_format(record_date, 'yyyy-MM') AS year_month
FROM coded
WHERE record_date IS NOT NULL
  AND workshop_code IS NOT NULL
  AND energy_code IS NOT NULL;

CREATE OR REPLACE TEMP VIEW kept AS
SELECT * EXCEPT (rn)
FROM (
  SELECT
    *,
    row_number() OVER (
      PARTITION BY record_date, workshop_code, energy_code
      ORDER BY updated_at DESC NULLS LAST, src_row
    ) AS rn
  FROM usable
) ranked
WHERE rn = 1;

CREATE OR REPLACE TEMP VIEW cons_rank AS
SELECT workshop_code, energy_code, consumption,
       row_number() OVER (PARTITION BY workshop_code, energy_code ORDER BY consumption, src_row) AS rn,
       count(*) OVER (PARTITION BY workshop_code, energy_code) AS n
FROM kept
WHERE consumption IS NOT NULL;

CREATE OR REPLACE TEMP VIEW bounds AS
SELECT
  p.workshop_code,
  p.energy_code,
  lo1.consumption + (p.h1 - floor(p.h1)) * (hi1.consumption - lo1.consumption) AS q1,
  lo3.consumption + (p.h3 - floor(p.h3)) * (hi3.consumption - lo3.consumption) AS q3
FROM (
  SELECT DISTINCT workshop_code, energy_code, n,
         (n - 1) * 0.25 AS h1,
         (n - 1) * 0.75 AS h3
  FROM cons_rank
) p
JOIN cons_rank lo1
  ON lo1.workshop_code = p.workshop_code AND lo1.energy_code = p.energy_code
 AND lo1.rn = floor(p.h1) + 1
JOIN cons_rank hi1
  ON hi1.workshop_code = p.workshop_code AND hi1.energy_code = p.energy_code
 AND hi1.rn = ceil(p.h1) + 1
JOIN cons_rank lo3
  ON lo3.workshop_code = p.workshop_code AND lo3.energy_code = p.energy_code
 AND lo3.rn = floor(p.h3) + 1
JOIN cons_rank hi3
  ON hi3.workshop_code = p.workshop_code AND hi3.energy_code = p.energy_code
 AND hi3.rn = ceil(p.h3) + 1;

CREATE OR REPLACE TEMP VIEW adjusted AS
SELECT
  k.src_row, k.record_date, k.workshop_code, k.energy_code,
  CASE
    WHEN k.consumption > (b.q3 + 3 * (b.q3 - b.q1)) THEN NULL
    WHEN k.consumption < 0 THEN -k.consumption
    ELSE k.consumption
  END AS consumption,
  k.unit, k.unit_price, k.cost, k.output_qty, k.output_unit, k.avg_temperature,
  k.record_status, k.data_source, k.updated_at, k.year_month
FROM kept k
LEFT JOIN bounds b
  ON b.workshop_code = k.workshop_code AND b.energy_code = k.energy_code;

CREATE OR REPLACE TEMP VIEW cons_month_rank AS
SELECT workshop_code, energy_code, year_month, consumption,
       row_number() OVER (
         PARTITION BY workshop_code, energy_code, year_month ORDER BY consumption
       ) AS rn,
       count(*) OVER (PARTITION BY workshop_code, energy_code, year_month) AS n
FROM adjusted
WHERE consumption IS NOT NULL;

CREATE OR REPLACE TEMP VIEW cons_month AS
SELECT p.workshop_code, p.energy_code, p.year_month,
       lo.consumption + (p.h - floor(p.h)) * (hi.consumption - lo.consumption) AS med
FROM (
  SELECT DISTINCT workshop_code, energy_code, year_month, (n - 1) * 0.5 AS h
  FROM cons_month_rank
) p
JOIN cons_month_rank lo
  ON lo.workshop_code = p.workshop_code AND lo.energy_code = p.energy_code
 AND lo.year_month = p.year_month AND lo.rn = floor(p.h) + 1
JOIN cons_month_rank hi
  ON hi.workshop_code = p.workshop_code AND hi.energy_code = p.energy_code
 AND hi.year_month = p.year_month AND hi.rn = ceil(p.h) + 1;

CREATE OR REPLACE TEMP VIEW cons_1 AS
SELECT
  a.src_row, a.record_date, a.workshop_code, a.energy_code,
  COALESCE(a.consumption, m.med) AS consumption,
  a.unit, a.unit_price, a.cost, a.output_qty, a.output_unit, a.avg_temperature,
  a.record_status, a.data_source, a.updated_at, a.year_month
FROM adjusted a
LEFT JOIN cons_month m
  ON m.workshop_code = a.workshop_code AND m.energy_code = a.energy_code
 AND m.year_month = a.year_month;

CREATE OR REPLACE TEMP VIEW cons_all_rank AS
SELECT workshop_code, energy_code, consumption,
       row_number() OVER (PARTITION BY workshop_code, energy_code ORDER BY consumption) AS rn,
       count(*) OVER (PARTITION BY workshop_code, energy_code) AS n
FROM cons_1
WHERE consumption IS NOT NULL;

CREATE OR REPLACE TEMP VIEW cons_all AS
SELECT p.workshop_code, p.energy_code,
       lo.consumption + (p.h - floor(p.h)) * (hi.consumption - lo.consumption) AS med
FROM (
  SELECT DISTINCT workshop_code, energy_code, (n - 1) * 0.5 AS h FROM cons_all_rank
) p
JOIN cons_all_rank lo
  ON lo.workshop_code = p.workshop_code AND lo.energy_code = p.energy_code
 AND lo.rn = floor(p.h) + 1
JOIN cons_all_rank hi
  ON hi.workshop_code = p.workshop_code AND hi.energy_code = p.energy_code
 AND hi.rn = ceil(p.h) + 1;

CREATE OR REPLACE TEMP VIEW cons_2 AS
SELECT
  c.src_row, c.record_date, c.workshop_code, c.energy_code,
  COALESCE(c.consumption, m.med) AS consumption,
  c.unit, c.unit_price, c.cost, c.output_qty, c.output_unit, c.avg_temperature,
  c.record_status, c.data_source, c.updated_at, c.year_month
FROM cons_1 c
LEFT JOIN cons_all m
  ON m.workshop_code = c.workshop_code AND m.energy_code = c.energy_code;

CREATE OR REPLACE TEMP VIEW price_base AS
SELECT
  src_row, record_date, workshop_code, energy_code, consumption, unit,
  CASE WHEN unit_price IS NULL OR unit_price <= 0 THEN NULL ELSE unit_price END AS unit_price,
  cost, output_qty, output_unit, avg_temperature, record_status, data_source, updated_at, year_month
FROM cons_2;

CREATE OR REPLACE TEMP VIEW price_month_rank AS
SELECT energy_code, year_month, unit_price,
       row_number() OVER (PARTITION BY energy_code, year_month ORDER BY unit_price) AS rn,
       count(*) OVER (PARTITION BY energy_code, year_month) AS n
FROM price_base
WHERE unit_price IS NOT NULL;

CREATE OR REPLACE TEMP VIEW price_month AS
SELECT p.energy_code, p.year_month,
       lo.unit_price + (p.h - floor(p.h)) * (hi.unit_price - lo.unit_price) AS med
FROM (
  SELECT DISTINCT energy_code, year_month, (n - 1) * 0.5 AS h FROM price_month_rank
) p
JOIN price_month_rank lo
  ON lo.energy_code = p.energy_code AND lo.year_month = p.year_month
 AND lo.rn = floor(p.h) + 1
JOIN price_month_rank hi
  ON hi.energy_code = p.energy_code AND hi.year_month = p.year_month
 AND hi.rn = ceil(p.h) + 1;

CREATE OR REPLACE TEMP VIEW price_1 AS
SELECT
  b.src_row, b.record_date, b.workshop_code, b.energy_code, b.consumption, b.unit,
  COALESCE(b.unit_price, m.med) AS unit_price,
  b.cost, b.output_qty, b.output_unit, b.avg_temperature,
  b.record_status, b.data_source, b.updated_at, b.year_month
FROM price_base b
LEFT JOIN price_month m
  ON m.energy_code = b.energy_code AND m.year_month = b.year_month;

CREATE OR REPLACE TEMP VIEW price_all_rank AS
SELECT energy_code, unit_price,
       row_number() OVER (PARTITION BY energy_code ORDER BY unit_price) AS rn,
       count(*) OVER (PARTITION BY energy_code) AS n
FROM price_1
WHERE unit_price IS NOT NULL;

CREATE OR REPLACE TEMP VIEW price_all AS
SELECT p.energy_code,
       lo.unit_price + (p.h - floor(p.h)) * (hi.unit_price - lo.unit_price) AS med
FROM (
  SELECT DISTINCT energy_code, (n - 1) * 0.5 AS h FROM price_all_rank
) p
JOIN price_all_rank lo ON lo.energy_code = p.energy_code AND lo.rn = floor(p.h) + 1
JOIN price_all_rank hi ON hi.energy_code = p.energy_code AND hi.rn = ceil(p.h) + 1;

CREATE OR REPLACE TEMP VIEW price_2 AS
SELECT
  p.src_row, p.record_date, p.workshop_code, p.energy_code, p.consumption, p.unit,
  COALESCE(p.unit_price, m.med) AS unit_price,
  p.cost, p.output_qty, p.output_unit, p.avg_temperature,
  p.record_status, p.data_source, p.updated_at, p.year_month
FROM price_1 p
LEFT JOIN price_all m ON m.energy_code = p.energy_code;

CREATE OR REPLACE TEMP VIEW costed AS
SELECT
  price_2.*,
  round_half_even(consumption * unit_price, 2) AS calc_cost
FROM price_2;

CREATE OR REPLACE TEMP VIEW energy_fact AS
SELECT
  src_row,
  date_format(record_date, 'yyyy-MM-dd') AS record_date,
  workshop_code,
  energy_code,
  round_half_even(consumption, 3) AS consumption,
  unit,
  round_half_even(unit_price, 4) AS unit_price,
  round_half_even(
    CASE
      WHEN cost IS NULL OR (
        CASE
          WHEN abs(calc_cost) > 0
            THEN abs(COALESCE(cost, 0) - calc_cost) / abs(calc_cost)
          ELSE 0
        END
      ) > 0.05 THEN calc_cost
      ELSE cost
    END,
    2
  ) AS cost,
  record_status,
  round_half_even(avg_temperature, 2) AS avg_temperature,
  data_source,
  CASE WHEN record_status = '停产' THEN 0 ELSE 1 END AS is_production_day,
  date_format(updated_at, 'yyyy-MM-dd HH:mm:ss') AS updated_at,
  0 AS is_deleted
FROM costed;

CREATE OR REPLACE TEMP VIEW prod_rank AS
SELECT record_date, workshop_code, output_qty, src_row,
       row_number() OVER (PARTITION BY record_date, workshop_code ORDER BY output_qty) AS rn,
       count(*) OVER (PARTITION BY record_date, workshop_code) AS n
FROM kept
WHERE output_qty IS NOT NULL;

CREATE OR REPLACE TEMP VIEW prod_med AS
SELECT p.record_date, p.workshop_code,
       lo.output_qty + (p.h - floor(p.h)) * (hi.output_qty - lo.output_qty) AS output_qty,
       p.first_row
FROM (
  SELECT record_date, workshop_code, (n - 1) * 0.5 AS h, min(src_row) AS first_row
  FROM prod_rank
  GROUP BY record_date, workshop_code, n
) p
JOIN prod_rank lo
  ON lo.record_date = p.record_date AND lo.workshop_code = p.workshop_code
 AND lo.rn = floor(p.h) + 1
JOIN prod_rank hi
  ON hi.record_date = p.record_date AND hi.workshop_code = p.workshop_code
 AND hi.rn = ceil(p.h) + 1;

CREATE OR REPLACE TEMP VIEW prod_fact AS
SELECT
  date_format(g.record_date, 'yyyy-MM-dd') AS record_date,
  g.workshop_code,
  round_half_even(g.output_qty, 3) AS output_qty,
  f.output_unit
FROM prod_med g
JOIN kept f ON f.src_row = g.first_row;

CREATE OR REPLACE TEMP VIEW dim_calendar AS
SELECT
  date_format(d.calendar_date, 'yyyy-MM-dd') AS calendar_date,
  year(d.calendar_date) AS year,
  quarter(d.calendar_date) AS quarter,
  month(d.calendar_date) AS month,
  date_format(d.calendar_date, 'yyyy-MM') AS year_month,
  ((dayofweek(d.calendar_date) + 5) % 7) + 1 AS day_of_week,
  CASE ((dayofweek(d.calendar_date) + 5) % 7) + 1
    WHEN 1 THEN 'Monday'
    WHEN 2 THEN 'Tuesday'
    WHEN 3 THEN 'Wednesday'
    WHEN 4 THEN 'Thursday'
    WHEN 5 THEN 'Friday'
    WHEN 6 THEN 'Saturday'
    ELSE 'Sunday'
  END AS weekday_name,
  CASE WHEN ((dayofweek(d.calendar_date) + 5) % 7) + 1 >= 6 THEN 1 ELSE 0 END AS is_weekend,
  h.holiday_name,
  CASE WHEN h.holiday_name IS NULL THEN 0 ELSE 1 END AS is_holiday
FROM (
  SELECT explode(sequence(
    (SELECT least(DATE '2024-01-01', COALESCE(min(record_date), DATE '2024-01-01')) FROM kept),
    (SELECT greatest(DATE '2025-12-31', COALESCE(max(record_date), DATE '2025-12-31')) FROM kept),
    INTERVAL 1 DAY
  )) AS calendar_date
) d
LEFT JOIN holiday_range h
  ON d.calendar_date BETWEEN h.start_date AND h.end_date;

INSERT OVERWRITE DIRECTORY '__OUT_DIR__/clean_energy'
USING csv OPTIONS (header 'true')
SELECT record_date, workshop_code, energy_code, consumption, unit, unit_price, cost,
       record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted
FROM energy_fact
ORDER BY src_row;

INSERT OVERWRITE DIRECTORY '__OUT_DIR__/clean_production'
USING csv OPTIONS (header 'true')
SELECT record_date, workshop_code, output_qty, output_unit
FROM prod_fact
ORDER BY record_date, workshop_code;

INSERT OVERWRITE DIRECTORY '__OUT_DIR__/dim_calendar'
USING csv OPTIONS (header 'true')
SELECT calendar_date, year, quarter, month, year_month, day_of_week,
       weekday_name, is_weekend, holiday_name, is_holiday
FROM dim_calendar
ORDER BY calendar_date;

INSERT OVERWRITE DIRECTORY '__OUT_DIR__/clean_summary'
USING csv OPTIONS (header 'true')
SELECT
  (SELECT count(*) FROM raw_rows) AS raw_rows,
  (SELECT count(*) FROM energy_fact) AS energy_rows,
  (SELECT count(*) FROM prod_fact) AS production_rows,
  (SELECT count(*) FROM coded
     WHERE record_date IS NULL OR workshop_code IS NULL OR energy_code IS NULL) AS rejected_key_rows,
  (SELECT count(*) FROM usable) - (SELECT count(*) FROM kept) AS duplicate_rows;

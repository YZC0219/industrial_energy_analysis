-- 工业能耗原始 CSV 的声明式清洗（DuckDB）
-- 口径与 src/clean_data.py 一致：先定编码，再按业务键去重，离群只置空，
-- 然后取绝对值、分组中位数插补、费用按量×价重算。不改主调度链路。
--
-- 在项目根目录执行（需已安装 DuckDB 1.4）：
--   duckdb -c ".read sql/declarative/energy_clean_duckdb.sql"
-- 产物：output/declarative/clean_energy.csv
--       output/declarative/clean_production.csv
--       output/declarative/dim_calendar.csv
--       output/declarative/clean_summary.csv

SET threads = 1;

CREATE OR REPLACE MACRO norm_text(s) AS
  NULLIF(
    TRIM(
      REPLACE(REPLACE(REPLACE(s, chr(12288), ''), chr(65279), ''), chr(8203), '')
    ),
    ''
  );

-- 与 NumPy/pandas round 相同：先放大到整数位，最近整数，恰好 .5 时向偶数。
CREATE OR REPLACE MACRO round_half_even(x, d) AS (
  CASE
    WHEN x IS NULL THEN NULL
    ELSE (
      SELECT sign(x) * (
        CASE
          WHEN frac > 0.5 THEN base + 1
          WHEN frac < 0.5 THEN base
          WHEN CAST(base AS HUGEINT) % 2 = 0 THEN base
          ELSE base + 1
        END
      ) / scale
      FROM (
        SELECT
          pow(10, d) AS scale,
          floor(abs(x) * pow(10, d)) AS base,
          abs(x) * pow(10, d) - floor(abs(x) * pow(10, d)) AS frac
      ) round_input
    )
  END
);

CREATE OR REPLACE MACRO parse_record_date(s) AS
  CAST(COALESCE(
    try_strptime(s, '%Y-%m-%d'),
    try_strptime(s, '%Y/%m/%d'),
    try_strptime(s, '%Y.%m.%d'),
    try_strptime(s, '%Y年%m月%d日'),
    try_strptime(s, '%Y-%m-%d %H:%M:%S'),
    try_strptime(s, '%Y/%m/%d %H:%M:%S')
  ) AS DATE);

CREATE OR REPLACE TEMP TABLE workshop_alias (name VARCHAR, code VARCHAR);
INSERT INTO workshop_alias VALUES
  ('熔炼车间', 'W01'), ('熔炼', 'W01'),
  ('轧制车间', 'W02'), ('轧制', 'W02'),
  ('热处理车间', 'W03'), ('热处理', 'W03'),
  ('机加工车间', 'W04'), ('机加工', 'W04'), ('机加车间', 'W04'),
  ('表面处理车间', 'W05'), ('表面处理', 'W05'), ('表处车间', 'W05'),
  ('装配车间', 'W06'), ('装配', 'W06'), ('总装车间', 'W06'),
  ('动力站', 'W07'), ('动力车间', 'W07'),
  ('包装车间', 'W08'), ('包装', 'W08');

CREATE OR REPLACE TEMP TABLE energy_alias (name VARCHAR, code VARCHAR);
INSERT INTO energy_alias VALUES
  ('电力', 'E01'), ('电', 'E01'), ('外购电', 'E01'), ('电力度', 'E01'),
  ('天然气', 'E02'), ('天燃气', 'E02'),
  ('蒸汽', 'E03'), ('蒸气', 'E03'),
  ('工业水', 'E04'), ('自来水', 'E04'), ('新水', 'E04'),
  ('压缩空气', 'E05'), ('压缩风', 'E05'),
  ('柴油', 'E06'), ('0#柴油', 'E06');

CREATE OR REPLACE TEMP TABLE canonical_unit (code VARCHAR, unit VARCHAR);
INSERT INTO canonical_unit VALUES
  ('E01', 'kWh'), ('E02', 'm³'), ('E03', 't'),
  ('E04', 'm³'), ('E05', 'm³'), ('E06', 'kg');

CREATE OR REPLACE TEMP TABLE holiday_range (start_date DATE, end_date DATE, holiday_name VARCHAR);
INSERT INTO holiday_range VALUES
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
  (DATE '2025-10-01', DATE '2025-10-08', '国庆节/中秋节');

CREATE OR REPLACE TEMP TABLE raw AS
SELECT
  row_number() OVER () AS src_row,
  record_date, workshop_code, workshop_name, energy_code, energy_name,
  consumption, unit, unit_price, cost, output_qty, output_unit,
  avg_temperature, record_status, data_source, updated_at
FROM read_csv('data/raw_energy_data.csv', header = true, all_varchar = true);

CREATE OR REPLACE TEMP TABLE normed AS
SELECT
  src_row,
  norm_text(record_date) AS record_date,
  norm_text(workshop_code) AS workshop_code,
  norm_text(workshop_name) AS workshop_name,
  norm_text(energy_code) AS energy_code,
  norm_text(energy_name) AS energy_name,
  consumption, unit_price, cost, output_qty, output_unit, avg_temperature,
  norm_text(unit) AS unit,
  norm_text(record_status) AS record_status,
  norm_text(data_source) AS data_source,
  norm_text(updated_at) AS updated_at
FROM raw;

CREATE OR REPLACE TEMP TABLE resolved AS
SELECT
  n.src_row,
  parse_record_date(n.record_date) AS record_date,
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
  try_strptime(n.updated_at, '%Y-%m-%d %H:%M:%S') AS updated_at
FROM normed n
LEFT JOIN workshop_alias wa ON wa.name = n.workshop_name
LEFT JOIN energy_alias ea ON ea.name = n.energy_name;

CREATE OR REPLACE TEMP TABLE coded AS
SELECT
  r.src_row, r.record_date, r.workshop_code, r.energy_code, r.consumption,
  COALESCE(cu.unit, r.unit_raw) AS unit,
  r.unit_price, r.cost, r.output_qty, r.output_unit, r.avg_temperature,
  r.record_status, r.data_source, r.updated_at
FROM resolved r
LEFT JOIN canonical_unit cu ON cu.code = r.energy_code;

CREATE OR REPLACE TEMP TABLE usable AS
SELECT *, strftime(record_date, '%Y-%m') AS year_month
FROM coded
WHERE record_date IS NOT NULL
  AND workshop_code IS NOT NULL
  AND energy_code IS NOT NULL;

-- 同一业务键保留 updated_at 最新的一行；时间相同则保留文件中更早的一行。
CREATE OR REPLACE TEMP TABLE kept AS
SELECT * EXCLUDE (rn)
FROM (
  SELECT
    *,
    row_number() OVER (
      PARTITION BY record_date, workshop_code, energy_code
      ORDER BY updated_at DESC NULLS LAST, src_row
    ) AS rn
  FROM usable
)
WHERE rn = 1;

CREATE OR REPLACE TEMP TABLE bounds AS
SELECT
  workshop_code,
  energy_code,
  quantile_cont(consumption, 0.25) AS q1,
  quantile_cont(consumption, 0.75) AS q3
FROM kept
WHERE consumption IS NOT NULL
GROUP BY workshop_code, energy_code;

CREATE OR REPLACE TEMP TABLE adjusted AS
SELECT
  k.* REPLACE (
    CASE
      WHEN k.consumption > (b.q3 + 3 * (b.q3 - b.q1)) THEN NULL
      WHEN k.consumption < 0 THEN -k.consumption
      ELSE k.consumption
    END AS consumption
  )
FROM kept k
LEFT JOIN bounds b
  ON b.workshop_code = k.workshop_code
 AND b.energy_code = k.energy_code;

-- 第一轮插补用当月中位数；第二轮用已补上的值再算车间×能源中位数。
CREATE OR REPLACE TEMP TABLE cons_month AS
SELECT workshop_code, energy_code, year_month, median(consumption) AS med
FROM adjusted
GROUP BY workshop_code, energy_code, year_month;

CREATE OR REPLACE TEMP TABLE cons_1 AS
SELECT a.* REPLACE (COALESCE(a.consumption, m.med) AS consumption)
FROM adjusted a
LEFT JOIN cons_month m
  ON m.workshop_code = a.workshop_code
 AND m.energy_code = a.energy_code
 AND m.year_month = a.year_month;

CREATE OR REPLACE TEMP TABLE cons_all AS
SELECT workshop_code, energy_code, median(consumption) AS med
FROM cons_1
GROUP BY workshop_code, energy_code;

CREATE OR REPLACE TEMP TABLE cons_2 AS
SELECT c.* REPLACE (COALESCE(c.consumption, m.med) AS consumption)
FROM cons_1 c
LEFT JOIN cons_all m
  ON m.workshop_code = c.workshop_code
 AND m.energy_code = c.energy_code;

CREATE OR REPLACE TEMP TABLE price_base AS
SELECT * REPLACE (
  CASE
    WHEN unit_price IS NULL OR unit_price <= 0 THEN NULL
    ELSE unit_price
  END AS unit_price
)
FROM cons_2;

CREATE OR REPLACE TEMP TABLE price_month AS
SELECT energy_code, year_month, median(unit_price) AS med
FROM price_base
GROUP BY energy_code, year_month;

CREATE OR REPLACE TEMP TABLE price_1 AS
SELECT p.* REPLACE (COALESCE(p.unit_price, m.med) AS unit_price)
FROM price_base p
LEFT JOIN price_month m
  ON m.energy_code = p.energy_code
 AND m.year_month = p.year_month;

CREATE OR REPLACE TEMP TABLE price_all AS
SELECT energy_code, median(unit_price) AS med
FROM price_1
GROUP BY energy_code;

CREATE OR REPLACE TEMP TABLE price_2 AS
SELECT p.* REPLACE (COALESCE(p.unit_price, m.med) AS unit_price)
FROM price_1 p
LEFT JOIN price_all m ON m.energy_code = p.energy_code;

CREATE OR REPLACE TEMP TABLE costed AS
SELECT
  price_2.*,
  round_half_even(price_2.consumption * price_2.unit_price, 2) AS calc_cost
FROM price_2;

CREATE OR REPLACE TEMP TABLE energy_fact AS
SELECT
  src_row,
  strftime(record_date, '%Y-%m-%d') AS record_date,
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
  strftime(updated_at, '%Y-%m-%d %H:%M:%S') AS updated_at,
  0 AS is_deleted,
  output_qty,
  output_unit
FROM costed;

CREATE OR REPLACE TEMP TABLE prod_fact AS
SELECT
  strftime(g.record_date, '%Y-%m-%d') AS record_date,
  g.workshop_code,
  round_half_even(g.output_qty, 3) AS output_qty,
  f.output_unit
FROM (
  SELECT record_date, workshop_code, median(output_qty) AS output_qty, min(src_row) AS src_row
  FROM kept
  WHERE output_qty IS NOT NULL
  GROUP BY record_date, workshop_code
) g
JOIN kept f ON f.src_row = g.src_row;

CREATE OR REPLACE TEMP TABLE date_bounds AS
SELECT
  least(DATE '2024-01-01', COALESCE(min(CAST(record_date AS DATE)), DATE '2024-01-01')) AS start_date,
  greatest(DATE '2025-12-31', COALESCE(max(CAST(record_date AS DATE)), DATE '2025-12-31')) AS end_date
FROM (
  SELECT record_date FROM energy_fact
  UNION ALL
  SELECT record_date FROM prod_fact
);

CREATE OR REPLACE TEMP TABLE dim_calendar AS
SELECT
  strftime(d.calendar_date, '%Y-%m-%d') AS calendar_date,
  year(d.calendar_date) AS year,
  quarter(d.calendar_date) AS quarter,
  month(d.calendar_date) AS month,
  strftime(d.calendar_date, '%Y-%m') AS year_month,
  isodow(d.calendar_date) AS day_of_week,
  CASE isodow(d.calendar_date)
    WHEN 1 THEN 'Monday'
    WHEN 2 THEN 'Tuesday'
    WHEN 3 THEN 'Wednesday'
    WHEN 4 THEN 'Thursday'
    WHEN 5 THEN 'Friday'
    WHEN 6 THEN 'Saturday'
    ELSE 'Sunday'
  END AS weekday_name,
  CASE WHEN isodow(d.calendar_date) >= 6 THEN 1 ELSE 0 END AS is_weekend,
  h.holiday_name,
  CASE WHEN h.holiday_name IS NULL THEN 0 ELSE 1 END AS is_holiday
FROM (
  SELECT CAST(generate_series AS DATE) AS calendar_date
  FROM date_bounds b,
       generate_series(b.start_date, b.end_date, INTERVAL 1 DAY)
) d
LEFT JOIN holiday_range h
  ON d.calendar_date BETWEEN h.start_date AND h.end_date;

COPY (
  SELECT
    record_date, workshop_code, energy_code, consumption, unit, unit_price, cost,
    record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted
  FROM energy_fact
  ORDER BY src_row
) TO 'output/declarative/clean_energy.csv' (HEADER, DELIMITER ',');

COPY (
  SELECT record_date, workshop_code, output_qty, output_unit
  FROM prod_fact
  ORDER BY record_date, workshop_code
) TO 'output/declarative/clean_production.csv' (HEADER, DELIMITER ',');

COPY (
  SELECT
    calendar_date, year, quarter, month, year_month, day_of_week,
    weekday_name, is_weekend, holiday_name, is_holiday
  FROM dim_calendar
  ORDER BY calendar_date
) TO 'output/declarative/dim_calendar.csv' (HEADER, DELIMITER ',');

COPY (
  SELECT
    (SELECT count(*) FROM raw) AS raw_rows,
    (SELECT count(*) FROM energy_fact) AS energy_rows,
    (SELECT count(*) FROM prod_fact) AS production_rows,
    (SELECT count(*) FROM coded
      WHERE record_date IS NULL OR workshop_code IS NULL OR energy_code IS NULL) AS rejected_key_rows,
    (SELECT count(*) FROM usable) - (SELECT count(*) FROM kept) AS duplicate_rows
) TO 'output/declarative/clean_summary.csv' (HEADER, DELIMITER ',');

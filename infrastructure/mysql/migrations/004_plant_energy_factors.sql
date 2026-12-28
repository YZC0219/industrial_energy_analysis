-- 每条用能记录仅选一个有效版本，缺少匹配版本时沿用能源品种的默认值。
-- Both dates are inclusive. The latest valid start wins, unique per plant and energy code.
-- Keep the recorded unit price and cost independent of the reference price.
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
    COALESCE(v.reference_price, e.reference_price) AS reference_price,
    f.consumption,
    f.unit,
    f.unit_price,
    f.cost,
    f.record_status,
    f.is_production_day,
    f.avg_temperature,
    ROUND(f.consumption * COALESCE(v.std_coal_factor, e.std_coal_factor), 3) AS std_coal_kgce,
    ROUND(f.consumption * COALESCE(v.co2_factor, e.co2_factor), 3) AS co2_kg
FROM fact_energy_consumption f
JOIN dim_workshop    w ON w.plant_id = f.plant_id AND w.workshop_code = f.workshop_code
JOIN dim_energy_type e ON e.energy_code   = f.energy_code
JOIN dim_calendar    c ON c.calendar_date = f.record_date
LEFT JOIN dim_energy_factor_version v ON v.id = (
    SELECT candidate.id
    FROM dim_energy_factor_version candidate
    WHERE candidate.plant_id = f.plant_id
      AND candidate.energy_code = f.energy_code
      AND candidate.effective_from <= f.record_date
      AND (candidate.effective_to IS NULL OR candidate.effective_to >= f.record_date)
    ORDER BY candidate.effective_from DESC
    LIMIT 1
)
WHERE f.is_deleted = 0;

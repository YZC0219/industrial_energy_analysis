import type { CustomProject } from './portfolio';
import type { UncertaintyItemInput } from './uncertainty';

export type QualityGrade = 'A' | 'B' | 'C' | 'D';

export interface EnterprisePlantSummary {
  plant_id: string;
  plant_name: string;
  industry: string;
  timezone: string;
  created_at: string;
  updated_at: string;
  watermark_utc: string | null;
  clean_row_count: number;
  active_meters: number;
  quarantine_count: number;
  batch_count: number;
  latest_quality_score: number;
  latest_grade: QualityGrade;
  last_ingested_at: string | null;
}

export interface EnterprisePlantsResponse {
  items: EnterprisePlantSummary[];
  can_write: boolean;
  subject: string | null;
}

export interface DataIngestPayload {
  plant_id: string;
  plant_name?: string;
  industry?: string;
  timezone?: string;
  source_name?: string;
  mode: 'incremental' | 'backfill';
  dry_run: boolean;
  allow_update?: boolean;
  csv: string;
}

export interface GapWindow {
  meter_id: string;
  start_utc: string;
  end_utc: string;
  missing_hours: number;
}

export interface IngestionBatchSummary {
  batch_id: string;
  plant_id: string;
  actor: string;
  source_name: string;
  mode: 'incremental' | 'backfill';
  total_rows: number;
  inserted_rows: number;
  updated_rows: number;
  unchanged_rows: number;
  quarantined_rows: number;
  watermark_before: string | null;
  watermark_after: string | null;
  quality_score: number;
  created_at: string;
}

export interface QuarantineRow {
  id?: number;
  batch_id: string;
  plant_id: string;
  row_number: number;
  raw_payload: Record<string, unknown>;
  error_code: string;
  error_detail: string;
  created_at: string;
}

export interface MeterSummaryRow {
  meter_id: string;
  row_count: number;
  min_timestamp_utc: string;
  max_timestamp_utc: string;
  total_kwh: number;
  avg_kwh: number;
  max_kwh: number;
  gap_count: number;
  missing_hours: number;
}

export interface EnterpriseQualityReport {
  plant: {
    plant_id: string;
    plant_name: string;
    industry: string;
    timezone: string;
    created_at: string;
    updated_at: string;
  };
  watermark_utc: string | null;
  quality_score: number;
  grade: QualityGrade;
  completeness_score: number;
  validity_score: number;
  timeliness_score: number;
  consistency_score: number;
  coverage_score: number;
  dimensions: {
    completeness: {
      score: number;
      gap_count: number;
      missing_hours_total: number;
      expected_hours_total: number;
      observed_hours_total: number;
    };
    validity: {
      score: number;
      clean_rows: number;
      quarantined_rows: number;
      clean_ratio: number;
      spike_count: number;
    };
    timeliness: {
      score: number;
      watermark_utc: string | null;
      latest_batch_at: string | null;
      late_arriving_rows: number;
      late_arriving_ratio: number;
    };
    consistency: {
      score: number;
      total_ingested_rows: number;
      duplicate_rows: number;
      conflict_rows: number;
      duplicate_rate: number;
      conflict_rate: number;
    };
    coverage: {
      score: number;
      active_meters: number;
      total_clean_rows: number;
      min_timestamp_utc: string | null;
      max_timestamp_utc: string | null;
    };
  };
  gap_windows: GapWindow[];
  recent_batches: IngestionBatchSummary[];
  recent_quarantine: QuarantineRow[];
  meter_summary: MeterSummaryRow[];
}

export interface DataIngestResponse {
  batch_id: string;
  plant_id: string;
  plant_name?: string;
  actor: string;
  source_name: string;
  mode: 'incremental' | 'backfill';
  dry_run: boolean;
  total_rows: number;
  inserted_rows: number;
  updated_rows: number;
  unchanged_rows: number;
  quarantined_rows: number;
  late_arriving_rows: number;
  watermark_before: string | null;
  watermark_after: string | null;
  quality_score?: number;
  grade?: QualityGrade;
  quality_report?: EnterpriseQualityReport;
}

export interface QuarantineListResponse {
  plant_id: string;
  items: QuarantineRow[];
}

export interface CarbonFactorItem {
  region: string;
  name_zh: string;
  name_en: string;
  factor_kg_per_kwh: number;
  reference: string;
}

export interface CarbonFactorsResponse {
  default_region: string;
  default_carbon_price_yuan_per_tco2: number;
  items: CarbonFactorItem[];
}

export interface HourlyProfilePoint {
  hour: number;
  kwh: number;
  kw: number;
  tariff_yuan_per_kwh: number;
  tier: 'peak' | 'flat' | 'valley';
  temperature_c: number | null;
  cost_yuan: number;
}

export interface TouTierSummary {
  hours: number[];
  hour_count: number;
  kwh: number;
  kwh_share_pct: number;
  cost_yuan: number;
  cost_share_pct: number;
  avg_tariff_yuan_per_kwh: number;
}

export interface MeterBreakdownRow {
  meter_id: string;
  row_count: number;
  total_kwh: number;
  share_pct: number;
  peak_kw: number;
  total_cost_yuan: number;
  co2_tco2: number;
}

export interface AnomalyHourRow {
  timestamp_utc: string;
  total_kwh: number;
  baseline_mean_kwh: number;
  z_score: number;
  tariff_yuan_per_kwh: number;
}

export interface ShiftCarbonDelta {
  region: string;
  factor_kg_per_kwh: number;
  carbon_price_yuan_per_tco2: number;
  runs_per_year: number;
  location_based_reduction_kg: number;
  location_based_reduction_tco2: number;
  annual_location_based_reduction_tco2: number;
  location_based_carbon_value_yuan_per_year: number;
  marginal_grid_reduction_kg: number;
  marginal_grid_reduction_tco2: number;
  annual_marginal_grid_reduction_tco2: number;
  marginal_carbon_value_yuan_per_year: number;
  is_energy_conserving: boolean;
}

export interface ShiftScenarioRow {
  key: string;
  label_zh: string;
  label_en: string;
  flex_pct: number;
  block_hours: number;
  idle_kw: number;
  requires_idle_confirm: boolean;
  before_yuan: number;
  after_yuan: number;
  daily_saving_yuan: number;
  annual_saving_yuan: number;
  shift_saving_yuan: number;
  idle_saving_yuan: number;
  shifted_kwh: number;
  saved_kwh: number;
  peak_before_kw: number;
  peak_after_kw: number;
  peak_reduction_kw: number;
  peak_reduction_pct: number;
  adjusted_kwh_24h: number[];
  carbon: ShiftCarbonDelta;
}

export interface EnterpriseAnalyticsResponse {
  version: string;
  device_control: boolean;
  is_estimate: boolean;
  plant: {
    plant_id: string;
    plant_name: string;
    industry: string;
    timezone: string;
    created_at: string;
    updated_at: string;
  };
  filters: {
    meter_id: string | null;
    date_utc: string | null;
    block_hours: number;
    runs_per_year: number;
  };
  summary: {
    clean_rows_analyzed: number;
    active_meters: number;
    observed_days_count: number;
    observed_hours_count: number;
    profile_complete_24h: boolean;
    date_range_utc: {
      start: string;
      end: string;
    };
    tariff_source: 'ingested' | 'default_tou_fallback' | 'mixed';
    raw_total_kwh: number;
    raw_total_cost_yuan: number;
    daily_avg_kwh: number;
    daily_avg_cost_yuan: number;
    annual_est_kwh: number;
    annual_est_cost_yuan: number;
    peak_kw: number;
    avg_load_kw: number;
    load_factor_pct: number;
    best_shift_key: string | null;
    best_shift_daily_saving_yuan: number;
    best_shift_annual_saving_yuan: number;
  };
  carbon: {
    region: string;
    name_zh: string;
    name_en: string;
    factor_kg_per_kwh: number;
    reference: string;
    carbon_price_yuan_per_tco2: number;
    total_kwh: number;
    location_based_co2_kg: number;
    location_based_tco2: number;
    marginal_co2_kg: number;
    marginal_tco2: number;
    carbon_cost_yuan: number;
    hourly_marginal_factors_kg_per_kwh: number[];
    annual_location_based_tco2: number;
    annual_carbon_cost_yuan: number;
    accounting_note_zh: string;
    accounting_note_en: string;
  };
  hourly_profile: HourlyProfilePoint[];
  tou_breakdown: {
    peak: TouTierSummary;
    flat: TouTierSummary;
    valley: TouTierSummary;
  };
  meter_breakdown: MeterBreakdownRow[];
  anomaly_hours: AnomalyHourRow[];
  shift_scenarios: ShiftScenarioRow[];
  available_carbon_regions: CarbonFactorItem[];
}

export interface PortfolioCandidatesRequest {
  region?: string;
  custom_factor_kg_per_kwh?: number | null;
  carbon_price_yuan_per_tco2?: number;
  block_hours?: number;
  runs_per_year?: number;
  upfront_scale?: number;
}

export interface PortfolioCarbonDetail {
  project_id: string;
  annual_location_based_tco2: number;
  annual_marginal_grid_tco2: number;
  mac_yuan_per_tco2: number | null;
}

export interface EnterprisePortfolioBridgeResponse {
  version: string;
  device_control: boolean;
  is_estimate: boolean;
  plant_id: string;
  plant_name: string;
  region: string;
  factor_kg_per_kwh: number;
  carbon_price_yuan_per_tco2: number;
  runs_per_year: number;
  policy: Record<string, unknown>;
  projects: CustomProject[];
  uncertainty_items: UncertaintyItemInput[];
  carbon_details: PortfolioCarbonDetail[];
  total_potential_location_tco2_per_year: number;
}

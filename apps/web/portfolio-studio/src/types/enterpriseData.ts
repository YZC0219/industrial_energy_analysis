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

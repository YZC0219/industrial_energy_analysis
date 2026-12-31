export interface MvMeasureBucket {
  meter_days: number;
  tasks: number;
  actual_saving_yuan: number | null;
  actual_saved_kwh: number | null;
  bill_difference_yuan: number | null;
  price_effect_yuan: number | null;
  production_effect_yuan: number | null;
  weather_effect_yuan: number | null;
}

export interface MvSiteRow {
  site: string;
  rehearsals: number;
  cancelled: number;
  pending: number;
  uncredited: number;
  field_tasks: number;
  expected_saving_yuan: number | null;
  expected_saved_kwh: number | null;
  multi_day: MvMeasureBucket;
  single_day: MvMeasureBucket;
  confirmed: MvMeasureBucket;
}

export interface MvDayObservation {
  task_id: string;
  site: string;
  window_days: number;
  date_utc: string;
  actual_saving_yuan: number | null;
  actual_saved_kwh: number | null;
  bill_difference_yuan: number | null;
  price_effect_yuan: number | null;
  production_effect_yuan: number | null;
  weather_effect_yuan: number | null;
}

export interface MvSummaryResponse {
  start_utc: string | null;
  end_utc: string | null;
  currency: string;
  items: MvSiteRow[];
  totals: MvSiteRow;
  days: MvDayObservation[];
}

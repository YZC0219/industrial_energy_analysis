export interface UncertaintyItemInput {
  id: string;
  site: string;
  title?: string;
  upfront_yuan: number;
  net_yuan: number;
  saving_yuan?: number | null;
}

export interface UncertaintyParams {
  tariff_volatility: number;
  forecast_error_std: number;
  forecast_bias: number;
  tariff_correlation: number;
  simulations: number;
  seed: number;
}

export interface UncertaintyAnalyzePayload extends UncertaintyParams {
  items: UncertaintyItemInput[];
}

export interface UncertaintyHistogramBin {
  bin_low: number;
  bin_high: number;
  count: number;
  share: number;
}

export interface UncertaintyStressScenario {
  tariff_shock: number;
  forecast_shock: number;
  net_yuan: number;
  roi_pct: number | null;
}

export interface UncertaintyProjectContribution {
  id: string;
  site: string;
  title: string;
  upfront_yuan: number;
  deterministic_net_yuan: number;
  base_gross_saving_yuan: number;
  mean_net_yuan: number;
  std_net_yuan: number;
  p10_net_yuan: number;
  p50_net_yuan: number;
  p90_net_yuan: number;
  prob_positive_net: number;
  variance_share_pct: number;
}

export interface UncertaintyResponse {
  source?: string;
  proposal_id?: string;
  title?: string;
  status?: string;
  revision?: number;
  date_utc?: string | null;
  runs?: number | null;
  portfolio_token?: string | null;
  deterministic_net_yuan: number;
  total_upfront_yuan: number;
  total_gross_saving_yuan: number;
  mean_net_yuan: number;
  std_net_yuan: number;
  p05_net_yuan: number;
  p10_net_yuan: number;
  p50_net_yuan: number;
  p90_net_yuan: number;
  p95_net_yuan: number;
  cvar90_net_yuan: number;
  prob_positive_net: number;
  prob_beat_deterministic: number;
  downside_risk_yuan: number;
  risk_grade: 'low' | 'medium' | 'high';
  break_even_tariff_shock: number | null;
  break_even_tariff_shock_pct: number | null;
  stress_scenarios: UncertaintyStressScenario[];
  project_contributions: UncertaintyProjectContribution[];
  histogram: UncertaintyHistogramBin[];
  is_simulation: true;
  is_actual: false;
  device_control: false;
  seed: number;
  simulations: number;
  assumptions: {
    tariff_volatility: number;
    forecast_error_std: number;
    forecast_bias: number;
    tariff_correlation: number;
    stress_shocks: number[];
    forecast_stress_shocks: number[];
    formula: string;
  };
  note: string;
  note_en?: string;
}

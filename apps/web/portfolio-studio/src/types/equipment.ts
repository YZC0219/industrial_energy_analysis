export interface EquipmentSpec {
  id: string;
  rate: number;
  kwh_per_unit: number;
  on_kw: number;
  startup_cost: number;
  demand: number;
  ramp: number;
  min_up: number;
  max_starts: number;
  min_rate?: number;
  min_down?: number;
  maintenance_hours?: number[];
  baseline_units: number[];
  baseline_on: number[];
}

export interface EquipmentScheduleInputs {
  prices: number[];
  base_kw: number[];
  site_limit_kw: number;
  equipment: EquipmentSpec[];
  precedence?: [string, string][];
}

export interface EquipmentDemoResponse {
  inputs: EquipmentScheduleInputs;
  device_control: boolean;
  field_descriptions: {
    prices: string;
    base_kw: string;
    site_limit_kw: string;
    precedence: string;
    equipment: Record<string, string>;
  };
}

export interface EquipmentScheduleSeries {
  id: string;
  units: number[];
  on: number[];
  starts: number[];
}

export interface EquipmentSimulateResponse {
  data_source: string;
  tariff_source: string;
  baseline_cost_yuan: number;
  optimized_cost_yuan: number;
  daily_saving_yuan: number;
  schedules: EquipmentScheduleSeries[];
  mip_gap: number;
  constraints_reconciled: boolean;
  assumptions: string;
  baseline_peak_kw: number;
  optimized_peak_kw: number;
  device_control: boolean;
}

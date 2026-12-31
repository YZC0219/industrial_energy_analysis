export interface AuthUser {
  auth_mode: 'disabled' | 'token' | 'jwt';
  subject: string;
  role: 'group_admin' | 'plant_admin' | 'plant_viewer';
  can_write: boolean;
  is_group_admin: boolean;
  allowed_plant_ids: string[] | null;
}

export interface PortfolioCandidate {
  id: string;
  site: string;
  group: string;
  option_key?: string;
  title?: string;
  title_en?: string;
  status: string;
  selected?: boolean;
  upfront_yuan?: number | null;
  net_yuan?: number | null;
  saving_yuan?: number | null;
  staff?: number | null;
  lead_days?: number | null;
  risk_hours?: number | null;
  payback_runs?: number | null;
  reasons?: string[];
}

export interface FrontierPoint {
  budget_yuan: number;
  selected_count: number;
  total_upfront_yuan: number;
  total_net_yuan: number;
  total_staff: number;
  total_risk_hours: number;
  current?: boolean;
}

export interface PortfolioSummary {
  candidate_count: number;
  eligible_count: number;
  selected_count: number;
  total_upfront_yuan: number;
  remaining_budget_yuan: number;
  budget_utilization_pct: number;
  total_net_yuan: number;
  total_staff: number;
  remaining_staff: number;
  max_lead_days: number;
  total_risk_hours: number;
  binding_constraints: string[];
}

export interface PortfolioResult {
  version: string;
  source: 'opsd' | 'custom';
  date_utc?: string;
  mode?: 'auto' | 'baseline';
  runs?: number;
  portfolio_token: string;
  device_control: boolean;
  is_estimate: boolean;
  note: string;
  note_en?: string;
  policy: {
    budget_yuan: number;
    staff_limit: number;
    max_lead_days: number;
    max_risk_hours: number;
    max_total_risk_hours: number | null;
    max_projects: number | null;
    max_payback_runs: number | null;
    risk_penalty_yuan?: number;
  };
  summary: PortfolioSummary;
  selected: PortfolioCandidate[];
  candidates: PortfolioCandidate[];
  frontier: FrontierPoint[];
  site_errors?: Record<string, string>;
  projects?: CustomProject[];
}

export interface CustomProject {
  id: string;
  site: string;
  group: string;
  title: string;
  title_en?: string;
  upfront_yuan: number;
  net_yuan: number;
  saving_yuan?: number | null;
  staff: number;
  lead_days: number;
  risk_hours: number;
  payback_runs?: number | null;
  requires_idle_confirm?: boolean;
  confirm_idle?: boolean;
}

export interface DefaultsResponse {
  version: string;
  opsd_policy: Record<string, unknown>;
  enterprise_demo: {
    policy: Record<string, unknown>;
    projects: CustomProject[];
  };
}

export interface ProposalSummary {
  id: string;
  title: string;
  actor: string;
  status: 'proposed' | 'approved' | 'dispatched' | 'rejected' | 'withdrawn';
  revision: number;
  source: 'opsd' | 'custom';
  date_utc?: string | null;
  portfolio_token: string;
  selected_count: number;
  total_upfront_yuan: number;
  total_net_yuan: number;
  total_staff: number;
  total_risk_hours: number;
  dispatched?: boolean;
  dispatched_task_count?: number;
  dispatch_window_days?: number | null;
  replan_count?: number;
}

export interface ProposalsResponse {
  items: ProposalSummary[];
  can_write: boolean;
  subject: string;
}

export interface ExecutionItem {
  item_id: string;
  site: string;
  title: string;
  tracking_stage: string;
  task_id: string | null;
  owner: string | null;
  due_date: string | null;
  window_days: number | null;
}

export interface ExecutionStatus {
  proposal_id: string;
  status: string;
  revision: number;
  source: 'opsd' | 'custom';
  date_utc?: string | null;
  mode?: string | null;
  device_control: boolean;
  progress: {
    selected_count: number;
    dispatched_count: number;
    reviewed_count: number;
    cancelled_count: number;
    missing_count: number;
    mismatch_count: number;
  };
  expected: {
    is_estimate: true;
    total_net_yuan: number;
    total_upfront_yuan: number;
    runs: number | null;
  };
  replay: {
    is_actual: false;
    credited_to_portfolio_actuals: false;
    reviewed_count: number;
    constant_price_difference_yuan: number | null;
    adjusted_difference_yuan: number | null;
    bill_difference_yuan: number | null;
  };
  verified_actual: {
    is_actual: true;
    credited_to_portfolio_actuals: true;
    field_task_count: number;
    verified_task_count: number;
    actual_saving_yuan: number | null;
    realization_pct: null;
  };
  items: ExecutionItem[];
}

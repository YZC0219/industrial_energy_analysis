export type ReplanStage =
  | 'assigned'
  | 'in_progress'
  | 'implemented'
  | 'reviewed'
  | 'cancelled';

export interface ReplanFieldReferenceOption {
  field_task_id: string;
  observed_days: number;
  first_day: string;
  last_day: string;
  observed_total_yuan: number;
  average_day_yuan: number;
  difference_per_run_yuan: number;
}

export type ReplanReference =
  | { field_task_id: string }
  | { reported_net_yuan: number; source: string };

export interface ReplanConditions {
  as_of_day: number;
  staff_limit: number;
  restore_day: number | null;
  ready_days: Record<string, number>;
  remaining_days: Record<string, number>;
  references: Record<string, ReplanReference>;
}

export interface ReplanWindow {
  start_day: number | null;
  end_day: number | null;
  deferred: boolean;
  net_yuan?: number;
  staff?: number;
}

export interface ReplanReservation {
  start_day: number;
  end_day: number;
  deferred: boolean;
}

export interface ReplanVerifiedFieldEvidence {
  kind: 'verified_field';
  field_task_id: string;
  observed_days: number;
  first_day: string;
  last_day: string;
  observed_total_yuan: number;
  average_day_yuan: number;
  difference_per_run_yuan: number;
  runs: number;
  approved_per_run_yuan: number;
  projected_net_yuan: number;
  net_difference_yuan: number;
  payback_runs: number | null;
  credited_to_portfolio_actuals: false;
}

export interface ReplanReportedEvidence {
  kind: 'reported';
  reported_net_yuan: number;
  source: string;
  projected_net_yuan: number;
  net_difference_yuan: number;
  payback_runs: number | null;
  credited_to_portfolio_actuals: false;
}

export type ReplanEvidence = ReplanVerifiedFieldEvidence | ReplanReportedEvidence;

export interface ReplanPolicy {
  budget_yuan: number;
  staff_limit: number;
  max_lead_days: number;
  max_risk_hours: number;
  max_total_risk_hours: number | null;
  max_projects: number | null;
  max_payback_runs: number | null;
  risk_penalty_yuan: number;
  schedule_mode?: string;
}

export interface ReplanItem {
  id: string;
  site: string;
  group?: string;
  option_key?: string;
  title?: string;
  title_en?: string;
  upfront_yuan: number;
  net_yuan: number;
  saving_yuan?: number | null;
  per_run_yuan?: number | null;
  staff: number;
  lead_days: number;
  risk_hours: number;
  payback_runs?: number | null;
  approved: ReplanWindow;
  before: ReplanWindow;
  after?: ReplanWindow;
  reservation?: ReplanReservation;
  stage: ReplanStage;
  task_id: string | null;
  task_revision: number | null;
  reference_options?: ReplanFieldReferenceOption[];
  adjusted_net_yuan?: number;
  over_payback?: boolean;
  evidence?: ReplanEvidence | null;
  reasons?: string[];
  late_days?: number;
  overrun_days?: number;
}

export interface ReplanSummary {
  selected_count: number;
  net_yuan: number;
  upfront_yuan: number;
  risk_hours: number;
  risk_adjusted_utility_yuan: number;
  peak_staff: number;
  staff_days: number;
  completion_days: number;
}

export interface ReplanDeviations {
  first_shortage_day: number | null;
  peak_shortage: number;
  shortage_days: number;
  late_count: number;
  overrun_count: number;
  below_target_count: number;
  field_references: number;
}

export interface ReplanScheduleInterval {
  start_day: number;
  end_day: number;
  staff: number;
  project_ids: string[];
}

export interface ReplanPreviewResponse {
  proposal_id: string;
  revision: number;
  portfolio_token: string;
  conditions: ReplanConditions;
  device_control: boolean;
  is_estimate: true;
  preview_token: string;
  can_apply: boolean;
  reasons: string[];
  running_staff: number;
  remaining_count: number;
  deviations: ReplanDeviations;
  before: ReplanSummary;
  after: ReplanSummary | null;
  delta: ReplanSummary | null;
  schedule: ReplanScheduleInterval[];
  items: ReplanItem[];
}

export interface ReplanHistoryEntry {
  revision: number;
  recorded_at: string;
  actor: string;
  note: string;
  status?: string;
  plan_token?: string;
  plan: ReplanPreviewResponse;
}

export interface ReplanContextResponse {
  proposal_id: string;
  title: string;
  status: 'approved' | 'dispatched';
  revision: number;
  portfolio_token: string;
  policy: ReplanPolicy;
  runs: number | null;
  source: 'opsd' | 'custom';
  conditions: ReplanConditions;
  items: ReplanItem[];
  history: ReplanHistoryEntry[];
  device_control: boolean;
  subject: string;
  can_write: boolean;
}

export interface ReplanPreviewPayload {
  revision: number;
  conditions: ReplanConditions;
}

export interface ReplanApplyPayload extends ReplanPreviewPayload {
  preview_token: string;
  actor: string;
  note: string;
}

export interface ReplanApplyResponse {
  revision: number;
  status: 'approved' | 'dispatched';
  proposal_id: string;
  recorded_at: string;
  device_control: boolean;
  plan: ReplanPreviewResponse;
}

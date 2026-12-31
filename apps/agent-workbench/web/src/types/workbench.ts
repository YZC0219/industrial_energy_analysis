export type ProviderId = 'gemini' | 'deepseek' | 'codex';
export type JobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted';
export type StepStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted';
export type CodexReasoningEffort = '' | 'low' | 'medium' | 'high';

export interface RoleDefinition {
  id: string;
  name: string;
  provider: ProviderId;
  instruction: string;
}

export interface ProjectItem {
  id: string;
  name: string;
  directory: string;
  description: string;
  createdAt: string;
}

export interface JobStep {
  roleId: string;
  provider: ProviderId;
  status: StepStatus;
  result: string;
  finishedAt?: string;
}

export interface JobLogEntry {
  seq: number;
  at: string;
  text: string;
}

export interface JobItem {
  id: string;
  projectId: string;
  projectName: string;
  goal: string;
  allowWrite: boolean;
  steps: JobStep[];
  status: JobStatus;
  revision?: number;
  nextLogSeq?: number;
  logs: JobLogEntry[];
  error?: string;
  cancelRequested?: boolean;
  createdAt: string;
  startedAt?: string;
  finishedAt?: string;
}

export interface PublicSettings {
  deepseekModel: string;
  codexPath: string;
  geminiPath: string;
  codexReasoningEffort: CodexReasoningEffort;
  timeoutMinutes: number;
  hasDeepseekKey: boolean;
  detected: {
    codex: string;
    gemini: string;
  };
}

export interface WorkbenchState {
  projects: ProjectItem[];
  jobs: JobItem[];
  roles: RoleDefinition[];
  settings: PublicSettings;
}

export interface SseJobUpdatedPayload {
  job: Omit<JobItem, 'logs'>;
  revision: number;
}

export interface SseJobLogPayload {
  jobId: string;
  entry: JobLogEntry;
}

export interface CreateJobPayload {
  projectId: string;
  goal: string;
  allowWrite: boolean;
  steps: Array<{ roleId: string; provider: ProviderId }>;
}

export interface CreateProjectPayload {
  name: string;
  directory: string;
  description: string;
}

export interface UpdateSettingsPayload {
  deepseekModel: string;
  deepseekKey?: string;
  clearKey?: boolean;
  codexPath: string;
  geminiPath: string;
  codexReasoningEffort: CodexReasoningEffort;
  timeoutMinutes: number;
}

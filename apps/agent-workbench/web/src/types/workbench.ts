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
  stage?: number;
  lane?: string;
  status: StepStatus;
  result: string;
  error?: string;
  branch?: string;
  worktreePath?: string;
  diffStat?: string;
  finishedAt?: string;
}

export interface ManagedWorktree {
  jobId: string;
  stepIndex: number;
  lane: string;
  repoRoot: string;
  commonGitDir: string;
  baseCommit: string;
  branch: string;
  worktreePath: string;
  diffStat?: string;
  cleanupReason?: string;
  status: 'creating' | 'active' | 'dirty' | 'cleaned' | 'orphaned';
}

export interface JobLogEntry {
  seq: number;
  at: string;
  text: string;
  stage?: number;
  lane?: string;
  stepIndex?: number;
}

export interface JobItem {
  id: string;
  projectId: string;
  projectName: string;
  goal: string;
  allowWrite: boolean;
  useWorktree?: boolean;
  baseCommit?: string;
  steps: JobStep[];
  worktrees?: ManagedWorktree[];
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
  maxConcurrency: number;
  timeoutMinutes: number;
  hasDeepseekKey: boolean;
  detected: {
    codex: string;
    gemini: string;
  };
}

export interface RuntimeInfo {
  activeCount: number;
  maxConcurrency: number;
  queuedCount: number;
  activeJobIds: string[];
}

export interface WorkbenchState {
  projects: ProjectItem[];
  jobs: JobItem[];
  roles: RoleDefinition[];
  settings: PublicSettings;
  runtime?: RuntimeInfo;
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
  useWorktree?: boolean;
  steps: Array<{ roleId: string; provider: ProviderId; stage?: number; lane?: string }>;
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
  maxConcurrency: number;
  timeoutMinutes: number;
}

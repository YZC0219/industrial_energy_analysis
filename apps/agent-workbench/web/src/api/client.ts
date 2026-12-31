import type {
  CreateJobPayload,
  CreateProjectPayload,
  JobItem,
  ProjectItem,
  PublicSettings,
  UpdateSettingsPayload,
  WorkbenchState,
} from '../types/workbench';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers || {}),
    },
  });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { error: text || `HTTP ${res.status}` };
  }
  if (!res.ok) {
    const msg =
      typeof data === 'object' && data !== null && 'error' in data && typeof (data as { error: unknown }).error === 'string'
        ? (data as { error: string }).error
        : `请求失败 (${res.status})`;
    throw new Error(msg);
  }
  return data as T;
}

export const workbenchApi = {
  getState: () => requestJson<WorkbenchState>('/api/state'),
  createProject: (payload: CreateProjectPayload) =>
    requestJson<ProjectItem>('/api/projects', { method: 'POST', body: JSON.stringify(payload) }),
  createJob: (payload: CreateJobPayload) =>
    requestJson<JobItem>('/api/jobs', { method: 'POST', body: JSON.stringify(payload) }),
  cancelJob: (jobId: string) =>
    requestJson<{ ok: boolean }>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST', body: '{}' }),
  cleanupWorktrees: (jobId: string) =>
    requestJson<{ ok: boolean; results: Array<{ branch: string; status: string; reason?: string }> }>(
      `/api/jobs/${encodeURIComponent(jobId)}/cleanup-worktrees`,
      { method: 'POST', body: '{}' },
    ),
  updateSettings: (payload: UpdateSettingsPayload) =>
    requestJson<PublicSettings>('/api/settings', { method: 'PUT', body: JSON.stringify(payload) }),
};

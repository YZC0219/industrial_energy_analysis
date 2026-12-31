import type {
  EquipmentDemoResponse,
  EquipmentScheduleInputs,
  EquipmentSimulateResponse,
} from '../types/equipment';
import type { MvSummaryResponse } from '../types/mv';
import type {
  AuthUser,
  DefaultsResponse,
  ExecutionStatus,
  PortfolioResult,
  ProposalsResponse,
} from '../types/portfolio';

let accessToken: string | null = null;
let inflightRefresh: Promise<boolean> | null = null;

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export function clearMemoryToken(): void {
  accessToken = null;
}

async function refreshOnce(): Promise<boolean> {
  if (inflightRefresh) return inflightRefresh;
  inflightRefresh = (async () => {
    try {
      const res = await fetch('/api/v2/decisions/auth/refresh', {
        method: 'POST',
        credentials: 'same-origin',
      });
      if (!res.ok) {
        accessToken = null;
        return false;
      }
      const data = (await res.json()) as { access_token?: string };
      if (!data.access_token) return false;
      accessToken = data.access_token;
      return true;
    } catch {
      accessToken = null;
      return false;
    } finally {
      inflightRefresh = null;
    }
  })();
  return inflightRefresh;
}

async function fetchApi<T>(url: string, init: RequestInit = {}, retryAuth = true): Promise<T> {
  const headers: Record<string, string> = {
    ...(init.body ? { 'Content-Type': 'application/json' } : {}),
    ...(init.headers as Record<string, string> | undefined),
  };
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;

  const res = await fetch(url, { ...init, headers, credentials: 'same-origin' });
  if (res.status === 401 && retryAuth && !url.startsWith('/api/v2/decisions/auth/')) {
    const refreshed = await refreshOnce();
    if (refreshed) return fetchApi<T>(url, init, false);
  }
  const text = await res.text();
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = { detail: text || `HTTP ${res.status}` };
  }
  if (!res.ok) {
    const detail =
      typeof parsed === 'object' && parsed !== null && 'detail' in parsed
        ? String((parsed as { detail: unknown }).detail)
        : `请求失败 (${res.status})`;
    throw new ApiError(detail, res.status);
  }
  return parsed as T;
}

export const studioApi = {
  me: () => fetchApi<AuthUser>('/api/v2/decisions/auth/me'),
  login: async (username: string, password: string): Promise<AuthUser> => {
    const data = await fetchApi<{ access_token: string; user: AuthUser }>(
      '/api/v2/decisions/auth/login',
      { method: 'POST', body: JSON.stringify({ username, password }) },
      false,
    );
    accessToken = data.access_token;
    return data.user;
  },
  logout: async (): Promise<void> => {
    try {
      await fetchApi<{ ok: boolean }>('/api/v2/decisions/auth/logout', { method: 'POST' }, false);
    } finally {
      accessToken = null;
    }
  },
  defaults: () => fetchApi<DefaultsResponse>('/api/v2/decisions/opsd/portfolio/optimize/defaults'),
  optimize: (payload: Record<string, unknown>) =>
    fetchApi<PortfolioResult>('/api/v2/decisions/opsd/portfolio/optimize', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  importCsv: (payload: Record<string, unknown>) =>
    fetchApi<PortfolioResult>('/api/v2/decisions/opsd/portfolio/import-csv', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listProposals: () => fetchApi<ProposalsResponse>('/api/v2/decisions/opsd/portfolio/proposals'),
  createProposal: (payload: Record<string, unknown>) =>
    fetchApi<unknown>('/api/v2/decisions/opsd/portfolio/proposals', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  proposalEvent: (proposalId: string, payload: Record<string, unknown>) =>
    fetchApi<unknown>(`/api/v2/decisions/opsd/portfolio/proposals/${encodeURIComponent(proposalId)}/events`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  dispatchProposal: (proposalId: string, payload: Record<string, unknown>) =>
    fetchApi<unknown>(`/api/v2/decisions/opsd/portfolio/proposals/${encodeURIComponent(proposalId)}/dispatch`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  executionStatus: (proposalId: string) =>
    fetchApi<ExecutionStatus>(`/api/v2/decisions/opsd/portfolio/proposals/${encodeURIComponent(proposalId)}/execution`),
  equipmentDemo: () =>
    fetchApi<EquipmentDemoResponse>('/api/v2/decisions/equipment-schedule/demo'),
  equipmentSimulate: (payload: EquipmentScheduleInputs) =>
    fetchApi<EquipmentSimulateResponse>('/api/v2/decisions/equipment-schedule/simulate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  mvPortfolioSummary: (params?: { start?: string; end?: string }) => {
    const query = new URLSearchParams();
    if (params?.start) query.set('start', params.start);
    if (params?.end) query.set('end', params.end);
    const qs = query.toString();
    return fetchApi<MvSummaryResponse>(`/api/v2/decisions/opsd/portfolio/summary${qs ? `?${qs}` : ''}`);
  },
};

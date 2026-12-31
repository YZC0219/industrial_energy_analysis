import type {
  CarbonFactorsResponse,
  DataIngestPayload,
  DataIngestResponse,
  EnterpriseAnalyticsResponse,
  EnterprisePlantsResponse,
  EnterprisePortfolioBridgeResponse,
  EnterpriseQualityReport,
  PortfolioCandidatesRequest,
  QuarantineListResponse,
} from '../types/enterpriseData';
import type {
  EquipmentDemoResponse,
  EquipmentScheduleInputs,
  EquipmentSimulateResponse,
} from '../types/equipment';
import type { MvSummaryResponse } from '../types/mv';
import type {
  UncertaintyAnalyzePayload,
  UncertaintyParams,
  UncertaintyResponse,
} from '../types/uncertainty';
import type {
  ReplanApplyPayload,
  ReplanApplyResponse,
  ReplanContextResponse,
  ReplanPreviewPayload,
  ReplanPreviewResponse,
} from '../types/replan';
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

async function fetchText(url: string, retryAuth = true): Promise<string> {
  const headers: Record<string, string> = {};
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;

  const res = await fetch(url, { headers, credentials: 'same-origin' });
  if (res.status === 401 && retryAuth && !url.startsWith('/api/v2/decisions/auth/')) {
    const refreshed = await refreshOnce();
    if (refreshed) return fetchText(url, false);
  }
  const text = await res.text();
  if (!res.ok) {
    throw new ApiError(text || `请求失败 (${res.status})`, res.status);
  }
  return text;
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
  replanContext: (proposalId: string) =>
    fetchApi<ReplanContextResponse>(`/api/v2/decisions/opsd/portfolio/proposals/${encodeURIComponent(proposalId)}/replan`),
  previewReplan: (proposalId: string, payload: ReplanPreviewPayload) =>
    fetchApi<ReplanPreviewResponse>(
      `/api/v2/decisions/opsd/portfolio/proposals/${encodeURIComponent(proposalId)}/replan/preview`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),
  applyReplan: (proposalId: string, payload: ReplanApplyPayload) =>
    fetchApi<ReplanApplyResponse>(
      `/api/v2/decisions/opsd/portfolio/proposals/${encodeURIComponent(proposalId)}/replan`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),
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
  uncertaintyDemo: (params?: Partial<UncertaintyParams>) => {
    const query = new URLSearchParams();
    if (params?.tariff_volatility != null) query.set('tariff_volatility', String(params.tariff_volatility));
    if (params?.forecast_error_std != null) query.set('forecast_error_std', String(params.forecast_error_std));
    if (params?.forecast_bias != null) query.set('forecast_bias', String(params.forecast_bias));
    if (params?.tariff_correlation != null) query.set('tariff_correlation', String(params.tariff_correlation));
    if (params?.simulations != null) query.set('simulations', String(params.simulations));
    if (params?.seed != null) query.set('seed', String(params.seed));
    const qs = query.toString();
    return fetchApi<UncertaintyResponse>(
      `/api/v2/decisions/opsd/portfolio/uncertainty/demo${qs ? `?${qs}` : ''}`,
    );
  },
  uncertaintyAnalyze: (payload: UncertaintyAnalyzePayload) =>
    fetchApi<UncertaintyResponse>('/api/v2/decisions/opsd/portfolio/uncertainty/analyze', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  uncertaintyProposal: (proposalId: string, params: UncertaintyParams) =>
    fetchApi<UncertaintyResponse>(
      `/api/v2/decisions/opsd/portfolio/uncertainty/proposals/${encodeURIComponent(proposalId)}`,
      {
        method: 'POST',
        body: JSON.stringify(params),
      },
    ),
  dataPlants: () => fetchApi<EnterprisePlantsResponse>('/api/v2/decisions/data/plants'),
  dataTemplateCsv: (sample = true) =>
    fetchText(`/api/v2/decisions/data/template.csv?sample=${sample ? 'true' : 'false'}`),
  dataIngest: (payload: DataIngestPayload) =>
    fetchApi<DataIngestResponse>('/api/v2/decisions/data/ingest', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  dataQuality: (plantId: string) =>
    fetchApi<EnterpriseQualityReport>(
      `/api/v2/decisions/data/quality/${encodeURIComponent(plantId)}`,
    ),
  dataQuarantine: (plantId: string, limit = 50) =>
    fetchApi<QuarantineListResponse>(
      `/api/v2/decisions/data/quarantine/${encodeURIComponent(plantId)}?limit=${encodeURIComponent(String(limit))}`,
    ),
  dataCarbonFactors: () => fetchApi<CarbonFactorsResponse>('/api/v2/decisions/data/carbon-factors'),
  dataAnalytics: (
    plantId: string,
    params?: {
      region?: string;
      carbon_price_yuan_per_tco2?: number;
      block_hours?: number;
      runs_per_year?: number;
      meter_id?: string;
      date_utc?: string;
    },
  ) => {
    const query = new URLSearchParams();
    if (params?.region) query.set('region', params.region);
    if (params?.carbon_price_yuan_per_tco2 != null) {
      query.set('carbon_price_yuan_per_tco2', String(params.carbon_price_yuan_per_tco2));
    }
    if (params?.block_hours != null) query.set('block_hours', String(params.block_hours));
    if (params?.runs_per_year != null) query.set('runs_per_year', String(params.runs_per_year));
    if (params?.meter_id) query.set('meter_id', params.meter_id);
    if (params?.date_utc) query.set('date_utc', params.date_utc);
    const qs = query.toString();
    return fetchApi<EnterpriseAnalyticsResponse>(
      `/api/v2/decisions/data/analytics/${encodeURIComponent(plantId)}${qs ? `?${qs}` : ''}`,
    );
  },
  dataPortfolioCandidates: (plantId: string, payload?: PortfolioCandidatesRequest) =>
    fetchApi<EnterprisePortfolioBridgeResponse>(
      `/api/v2/decisions/data/portfolio-candidates/${encodeURIComponent(plantId)}`,
      {
        method: 'POST',
        body: JSON.stringify(payload ?? {}),
      },
    ),
};

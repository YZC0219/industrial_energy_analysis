import { useCallback, useEffect, useMemo, useState, type ChangeEvent, type FormEvent } from 'react';
import { ApiError, studioApi } from '../api/client';
import type {
  CarbonFactorItem,
  DataIngestResponse,
  EnterpriseAnalyticsResponse,
  EnterprisePlantSummary,
  EnterprisePortfolioBridgeResponse,
  EnterpriseQualityReport,
  QualityGrade,
  QuarantineRow,
  ShiftScenarioRow,
} from '../types/enterpriseData';

interface Props {
  onUnauthorized: () => void;
  onImportToPortfolio?: (bridge: EnterprisePortfolioBridgeResponse) => void;
  onSendToUncertainty?: (bridge: EnterprisePortfolioBridgeResponse) => void;
}

const GRADE_STYLES: Record<QualityGrade, string> = {
  A: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
  B: 'border-sky-500/40 bg-sky-500/15 text-sky-300',
  C: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
  D: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
};

const TARIFF_SOURCE_ZH: Record<'ingested' | 'default_tou_fallback' | 'mixed', string> = {
  ingested: '实测分时电价',
  default_tou_fallback: '默认工业三段电价',
  mixed: '混合分时电价',
};

const TOU_TIER_META: readonly {
  key: 'peak' | 'flat' | 'valley';
  label: string;
  badgeCls: string;
  barFill: string;
}[] = [
  {
    key: 'peak',
    label: '峰段',
    badgeCls: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
    barFill: '#f43f5e',
  },
  {
    key: 'flat',
    label: '平段',
    badgeCls: 'border-sky-500/40 bg-sky-500/15 text-sky-300',
    barFill: '#38bdf8',
  },
  {
    key: 'valley',
    label: '谷段',
    badgeCls: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
    barFill: '#10b981',
  },
];

function fmtTs(ts: string | null | undefined): string {
  if (!ts) return '—';
  return ts.replace('T', ' ').replace('Z', ' UTC');
}

function fmtYuan(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value < 0 ? '-' : '';
  return `${sign}¥${Math.abs(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function fmtNum(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function ScoreBar({ score }: { score: number }) {
  const clamped = Math.max(0, Math.min(100, score));
  const fill = clamped >= 90 ? '#10b981' : clamped >= 75 ? '#0ea5e9' : clamped >= 60 ? '#f59e0b' : '#f43f5e';
  return (
    <svg viewBox="0 0 100 6" className="mt-1.5 h-1.5 w-full" aria-hidden="true">
      <rect x={0} y={0} width={100} height={6} rx={3} fill="#1e293b" />
      <rect x={0} y={0} width={clamped} height={6} rx={3} fill={fill} />
    </svg>
  );
}

function ShareBar({ pct, fill }: { pct: number; fill: string }) {
  const clamped = Math.max(0, Math.min(100, pct));
  return (
    <svg viewBox="0 0 100 5" className="mt-1 h-1.5 w-full" aria-hidden="true">
      <rect x={0} y={0} width={100} height={5} rx={2.5} fill="#1e293b" />
      <rect x={0} y={0} width={clamped} height={5} rx={2.5} fill={fill} />
    </svg>
  );
}

function HourlyShiftChart({
  analytics,
  selectedScenario,
}: {
  analytics: EnterpriseAnalyticsResponse;
  selectedScenario: ShiftScenarioRow | null;
}) {
  const profile = analytics.hourly_profile;
  const adjusted = selectedScenario?.adjusted_kwh_24h ?? null;

  const padLeft = 56;
  const padRight = 56;
  const padTop = 24;
  const padBottom = 38;
  const viewW = 760;
  const viewH = 264;
  const plotW = viewW - padLeft - padRight;
  const plotH = viewH - padTop - padBottom;
  const slotW = plotW / 24;
  const barW = 16;

  const maxKwhRaw = Math.max(
    ...profile.map(p => p.kwh),
    ...(adjusted ?? [0]),
    1,
  );
  const maxKwh = maxKwhRaw * 1.12;
  const maxTariffRaw = Math.max(...profile.map(p => p.tariff_yuan_per_kwh), 0.1);
  const maxTariff = maxTariffRaw * 1.15;

  const centerX = (h: number) => padLeft + h * slotW + slotW / 2;
  const yKwh = (v: number) => padTop + plotH - (Math.max(0, v) / maxKwh) * plotH;
  const yTariff = (p: number) => padTop + plotH - (Math.max(0, p) / maxTariff) * plotH;

  const adjustedPoints =
    adjusted && adjusted.length === 24
      ? adjusted.map((v, h) => `${centerX(h).toFixed(1)},${yKwh(v).toFixed(1)}`).join(' ')
      : '';

  const tariffPoints = profile
    .map(pt => `${centerX(pt.hour).toFixed(1)},${yTariff(pt.tariff_yuan_per_kwh).toFixed(1)}`)
    .join(' ');

  const gridFracs = [0, 0.25, 0.5, 0.75, 1];

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="font-medium text-slate-200">
          24 小时负荷曲线与移峰模拟对比
          {selectedScenario ? (
            <span className="ml-2 text-emerald-300">· 当前高亮：{selectedScenario.label_zh}</span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-3 text-[10px] text-slate-400">
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-sm bg-sky-400/70" />
            基准负荷 (kWh)
          </span>
          {selectedScenario && (
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-block h-0.5 w-4 rounded bg-emerald-400" />
              移峰后负荷 (kWh)
            </span>
          )}
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 border-t-2 border-dashed border-amber-400" />
            分时电价 (¥/kWh)
          </span>
        </div>
      </div>

      <svg
        viewBox={`0 0 ${viewW} ${viewH}`}
        className="h-64 w-full"
        role="img"
        aria-label="企业 24 小时用能与移峰对比图"
      >
        {/* Peak / Valley background bands */}
        {profile.map(pt => {
          if (pt.tier === 'flat') return null;
          const x = padLeft + pt.hour * slotW;
          return (
            <rect
              key={`band-${pt.hour}`}
              x={x}
              y={padTop}
              width={slotW}
              height={plotH}
              fill={pt.tier === 'peak' ? '#f43f5e' : '#10b981'}
              fillOpacity={0.07}
            />
          );
        })}

        {/* Horizontal gridlines + dual Y axes */}
        {gridFracs.map(frac => {
          const y = padTop + plotH - frac * plotH;
          const kwhTick = maxKwh * frac;
          const tariffTick = maxTariff * frac;
          return (
            <g key={`grid-${frac}`}>
              <line
                x1={padLeft}
                x2={padLeft + plotW}
                y1={y}
                y2={y}
                stroke="#1e293b"
                strokeWidth={1}
                strokeDasharray={frac === 0 ? undefined : '3 3'}
              />
              <text
                x={padLeft - 8}
                y={y + 3}
                textAnchor="end"
                className="fill-slate-400 text-[9px]"
              >
                {kwhTick >= 100 ? Math.round(kwhTick) : kwhTick.toFixed(1)}
              </text>
              <text
                x={padLeft + plotW + 8}
                y={y + 3}
                textAnchor="start"
                className="fill-amber-300/90 text-[9px]"
              >
                ¥{tariffTick.toFixed(2)}
              </text>
            </g>
          );
        })}

        {/* Axis titles */}
        <text x={padLeft} y={13} textAnchor="start" className="fill-sky-300 text-[9px] font-medium">
          小时负荷 (kWh)
        </text>
        <text x={padLeft + plotW} y={13} textAnchor="end" className="fill-amber-300 text-[9px] font-medium">
          分时电价 (¥/kWh)
        </text>

        {/* Baseline 24h kWh bars */}
        {profile.map(pt => {
          const barX = padLeft + pt.hour * slotW + (slotW - barW) / 2;
          const y = yKwh(pt.kwh);
          const h = Math.max(0, padTop + plotH - y);
          const adjVal = adjusted?.[pt.hour];
          return (
            <rect
              key={`bar-${pt.hour}`}
              x={barX}
              y={y}
              width={barW}
              height={h}
              rx={2.5}
              fill="#38bdf8"
              fillOpacity={0.55}
            >
              <title>
                {`${String(pt.hour).padStart(2, '0')}:00 (${pt.tier}) · 基准 ${pt.kwh.toFixed(1)} kWh${
                  adjVal != null ? ` → 移峰后 ${adjVal.toFixed(1)} kWh` : ''
                } · 电价 ¥${pt.tariff_yuan_per_kwh.toFixed(3)}/kWh`}
              </title>
            </rect>
          );
        })}

        {/* Selected shift scenario adjusted_kwh_24h polyline */}
        {adjusted && adjusted.length === 24 && (
          <g>
            <polyline
              fill="none"
              stroke="#10b981"
              strokeWidth={2.4}
              strokeLinejoin="round"
              strokeLinecap="round"
              points={adjustedPoints}
            />
            {adjusted.map((val, h) => (
              <circle
                key={`adj-${h}`}
                cx={centerX(h)}
                cy={yKwh(val)}
                r={3}
                fill="#10b981"
                stroke="#020617"
                strokeWidth={1}
              >
                <title>{`${String(h).padStart(2, '0')}:00 移峰后 ${val.toFixed(1)} kWh`}</title>
              </circle>
            ))}
          </g>
        )}

        {/* TOU tariff polyline */}
        <polyline
          fill="none"
          stroke="#fbbf24"
          strokeWidth={1.8}
          strokeDasharray="5 3"
          strokeLinejoin="round"
          points={tariffPoints}
        />
        {profile.map(pt => (
          <circle
            key={`tariff-${pt.hour}`}
            cx={centerX(pt.hour)}
            cy={yTariff(pt.tariff_yuan_per_kwh)}
            r={2.2}
            fill="#fbbf24"
          >
            <title>{`${String(pt.hour).padStart(2, '0')}:00 电价 ¥${pt.tariff_yuan_per_kwh.toFixed(4)}/kWh`}</title>
          </circle>
        ))}

        {/* X-axis ticks */}
        {profile.map(pt => {
          if (pt.hour % 2 !== 0 && pt.hour !== 23) return null;
          return (
            <text
              key={`x-${pt.hour}`}
              x={centerX(pt.hour)}
              y={padTop + plotH + 15}
              textAnchor="middle"
              className="fill-slate-400 text-[9px]"
            >
              {String(pt.hour).padStart(2, '0')}
            </text>
          );
        })}
        <text
          x={padLeft + plotW / 2}
          y={viewH - 6}
          textAnchor="middle"
          className="fill-slate-500 text-[9px]"
        >
          UTC 小时 (00–23) · 浅红背景为峰段，浅绿背景为谷段
        </text>
      </svg>
    </div>
  );
}

export function EnterpriseDataTab({
  onUnauthorized,
  onImportToPortfolio,
  onSendToUncertainty,
}: Props) {
  const [plants, setPlants] = useState<EnterprisePlantSummary[]>([]);
  const [canWrite, setCanWrite] = useState<boolean>(false);
  const [selectedPlantId, setSelectedPlantId] = useState<string>('');
  const [quality, setQuality] = useState<EnterpriseQualityReport | null>(null);
  const [quarantineRows, setQuarantineRows] = useState<QuarantineRow[]>([]);
  const [loadingList, setLoadingList] = useState<boolean>(true);
  const [loadingDetail, setLoadingDetail] = useState<boolean>(false);
  const [ingesting, setIngesting] = useState<boolean>(false);
  const [loadingSample, setLoadingSample] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [ingestResult, setIngestResult] = useState<DataIngestResponse | null>(null);

  // Analytics & Carbon / Shift closed-loop state
  const [carbonFactors, setCarbonFactors] = useState<CarbonFactorItem[]>([]);
  const [region, setRegion] = useState<string>('CN_NATIONAL');
  const [carbonPriceInput, setCarbonPriceInput] = useState<string>('90');
  const [blockHours, setBlockHours] = useState<number>(6);
  const [analytics, setAnalytics] = useState<EnterpriseAnalyticsResponse | null>(null);
  const [loadingAnalytics, setLoadingAnalytics] = useState<boolean>(false);
  const [analyticsError, setAnalyticsError] = useState<string | null>(null);
  const [selectedScenarioKey, setSelectedScenarioKey] = useState<string | null>(null);
  const [exportingTarget, setExportingTarget] = useState<'portfolio' | 'uncertainty' | null>(null);
  const [analyticsNonce, setAnalyticsNonce] = useState<number>(0);

  // Ingest form state
  const [plantIdInput, setPlantIdInput] = useState<string>('cn_plant_demo');
  const [plantNameInput, setPlantNameInput] = useState<string>('华东示范工厂');
  const [mode, setMode] = useState<'incremental' | 'backfill'>('incremental');
  const [dryRun, setDryRun] = useState<boolean>(false);
  const [csvText, setCsvText] = useState<string>('');

  const selectedPlant = useMemo(
    () => plants.find(p => p.plant_id === selectedPlantId) ?? null,
    [plants, selectedPlantId],
  );
  const selectedCleanRowCount = selectedPlant?.clean_row_count ?? 0;

  const parsedCarbonPrice = useMemo(() => {
    const trimmed = carbonPriceInput.trim();
    if (!trimmed) return 90;
    const n = Number(trimmed);
    if (!Number.isFinite(n) || n < 0) return 0;
    return Math.min(10000, n);
  }, [carbonPriceInput]);

  const regionOptions = useMemo(() => {
    if (carbonFactors.length > 0) return carbonFactors;
    return analytics?.available_carbon_regions ?? [];
  }, [carbonFactors, analytics]);

  const selectedScenario = useMemo(() => {
    if (!analytics || analytics.shift_scenarios.length === 0) return null;
    return (
      analytics.shift_scenarios.find(s => s.key === selectedScenarioKey) ??
      analytics.shift_scenarios.find(s => s.key === analytics.summary.best_shift_key) ??
      analytics.shift_scenarios[0]
    );
  }, [analytics, selectedScenarioKey]);

  const loadPlantDetail = useCallback(
    async (plantId: string) => {
      if (!plantId) {
        setQuality(null);
        setQuarantineRows([]);
        return;
      }
      setLoadingDetail(true);
      setError(null);
      try {
        const [qReport, qList] = await Promise.all([
          studioApi.dataQuality(plantId),
          studioApi.dataQuarantine(plantId, 50),
        ]);
        setQuality(qReport);
        setQuarantineRows(qList.items);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(err instanceof Error ? err.message : '加载工厂质量报告失败');
      } finally {
        setLoadingDetail(false);
      }
    },
    [onUnauthorized],
  );

  const loadPlants = useCallback(
    async (preferPlantId?: string) => {
      setLoadingList(true);
      setError(null);
      try {
        const res = await studioApi.dataPlants();
        setPlants(res.items);
        setCanWrite(res.can_write);
        const nextId =
          (preferPlantId && res.items.some(p => p.plant_id === preferPlantId) && preferPlantId) ||
          (selectedPlantId && res.items.some(p => p.plant_id === selectedPlantId) && selectedPlantId) ||
          res.items[0]?.plant_id ||
          '';
        setSelectedPlantId(nextId);
        if (nextId) {
          await loadPlantDetail(nextId);
        } else {
          setQuality(null);
          setQuarantineRows([]);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(err instanceof Error ? err.message : '加载企业工厂列表失败');
      } finally {
        setLoadingList(false);
      }
    },
    [loadPlantDetail, onUnauthorized, selectedPlantId],
  );

  useEffect(() => {
    void loadPlants();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await studioApi.dataCarbonFactors();
        if (cancelled) return;
        setCarbonFactors(res.items);
        if (res.default_region) setRegion(res.default_region);
        if (Number.isFinite(res.default_carbon_price_yuan_per_tco2)) {
          setCarbonPriceInput(String(res.default_carbon_price_yuan_per_tco2));
        }
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [onUnauthorized]);

  useEffect(() => {
    if (!selectedPlantId || selectedCleanRowCount <= 0) {
      setAnalytics(null);
      setAnalyticsError(null);
      setLoadingAnalytics(false);
      return;
    }
    let cancelled = false;
    setLoadingAnalytics(true);
    setAnalyticsError(null);
    (async () => {
      try {
        const res = await studioApi.dataAnalytics(selectedPlantId, {
          region,
          carbon_price_yuan_per_tco2: parsedCarbonPrice,
          block_hours: blockHours,
        });
        if (cancelled) return;
        setAnalytics(res);
        setSelectedScenarioKey(prev => {
          if (prev && res.shift_scenarios.some(s => s.key === prev)) return prev;
          return res.summary.best_shift_key ?? res.shift_scenarios[0]?.key ?? null;
        });
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setAnalytics(null);
        setAnalyticsError(err instanceof Error ? err.message : '加载企业用能与碳排分析失败');
      } finally {
        if (!cancelled) {
          setLoadingAnalytics(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [
    selectedPlantId,
    selectedCleanRowCount,
    region,
    parsedCarbonPrice,
    blockHours,
    analyticsNonce,
    onUnauthorized,
  ]);

  async function handleClosedLoopExport(target: 'portfolio' | 'uncertainty') {
    if (!selectedPlantId || exportingTarget) return;
    setExportingTarget(target);
    setAnalyticsError(null);
    try {
      const bridge = await studioApi.dataPortfolioCandidates(selectedPlantId, {
        region,
        carbon_price_yuan_per_tco2: parsedCarbonPrice,
        block_hours: blockHours,
      });
      if (target === 'portfolio') {
        onImportToPortfolio?.(bridge);
      } else {
        onSendToUncertainty?.(bridge);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setAnalyticsError(err instanceof Error ? err.message : '导出企业优化候选方案失败');
    } finally {
      setExportingTarget(null);
    }
  }

  async function handleLoadSampleCsv() {
    setLoadingSample(true);
    setError(null);
    try {
      const text = await studioApi.dataTemplateCsv(true);
      setCsvText(text.replace(/^\uFEFF/, ''));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : '加载 24h 示例 CSV 失败');
    } finally {
      setLoadingSample(false);
    }
  }

  async function handleCsvFileChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    setCsvText(text.replace(/^\uFEFF/, ''));
  }

  async function handleIngestSubmit(e: FormEvent) {
    e.preventDefault();
    if (!canWrite) return;
    const pid = plantIdInput.trim();
    if (!pid || !csvText.trim()) {
      setError('请填写工厂编号并填入或上传 CSV 遥测数据。');
      return;
    }
    setIngesting(true);
    setError(null);
    try {
      const res = await studioApi.dataIngest({
        plant_id: pid,
        plant_name: plantNameInput.trim() || undefined,
        mode,
        dry_run: dryRun,
        csv: csvText,
      });
      setIngestResult(res);
      if (!dryRun) {
        await loadPlants(pid);
        setAnalyticsNonce(n => n + 1);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : '数据接入失败');
    } finally {
      setIngesting(false);
    }
  }

  return (
    <div className="space-y-5">
      {/* Plant Selector Bar */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-white">
              已注册企业工厂与增量水位线 · {plants.length} 座
            </h2>
            <p className="text-[11px] text-slate-400">
              幂等去重 · 增量水位线追踪 · 坏数据自动隔离（Quarantine）· 5 维数据质量评分
            </p>
          </div>
          <button
            type="button"
            disabled={loadingList || loadingDetail}
            onClick={() => {
              void loadPlants(selectedPlantId);
              setAnalyticsNonce(n => n + 1);
            }}
            className="rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
          >
            {loadingList || loadingDetail ? '刷新中…' : '刷新数据状态'}
          </button>
        </div>

        {plants.length > 0 ? (
          <div className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {plants.map(p => {
              const active = p.plant_id === selectedPlantId;
              return (
                <button
                  key={p.plant_id}
                  type="button"
                  onClick={() => {
                    setSelectedPlantId(p.plant_id);
                    setPlantIdInput(p.plant_id);
                    setPlantNameInput(p.plant_name);
                    void loadPlantDetail(p.plant_id);
                  }}
                  className={`rounded-xl border p-3 text-left transition ${
                    active
                      ? 'border-emerald-500 bg-emerald-500/10'
                      : 'border-slate-800 bg-slate-950/70 hover:border-slate-700'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-white">{p.plant_name}</span>
                    <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${GRADE_STYLES[p.latest_grade]}`}>
                      {p.latest_grade} · {p.latest_quality_score.toFixed(1)}
                    </span>
                  </div>
                  <div className="mt-1 font-mono text-[10px] text-slate-400">{p.plant_id}</div>
                  <div className="mt-1.5 flex flex-wrap gap-2 text-[11px] text-slate-300">
                    <span>干净行 {p.clean_row_count}</span>
                    <span>隔离 {p.quarantine_count}</span>
                    <span>电表 {p.active_meters}</span>
                  </div>
                  <div className="mt-1 truncate text-[10px] text-slate-500">
                    水位线：{fmtTs(p.watermark_utc)}
                  </div>
                </button>
              );
            })}
          </div>
        ) : (
          <p className="mt-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4 text-center text-xs text-slate-400">
            尚无已接入的企业遥测数据。可在下方点击「载入 24h 示例 CSV」快速完成首次增量接入。
          </p>
        )}
      </section>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-xs text-rose-200">
          {error}
        </div>
      )}

      {ingestResult && (
        <div
          role="status"
          className="rounded-xl border border-emerald-500/40 bg-emerald-950/50 px-4 py-3 text-xs text-emerald-200"
        >
          <strong>{ingestResult.dry_run ? '预检完成 (Dry Run，未落库)' : '接入完成'}</strong> · 批次{' '}
          <span className="font-mono">{ingestResult.batch_id}</span> · 总计 {ingestResult.total_rows} 行（新增{' '}
          {ingestResult.inserted_rows} · 更新 {ingestResult.updated_rows} · 幂等跳过{' '}
          {ingestResult.unchanged_rows} · 隔离 {ingestResult.quarantined_rows}）
          {ingestResult.watermark_after ? ` · 最新水位线 ${fmtTs(ingestResult.watermark_after)}` : ''}
          {ingestResult.quality_score != null ? ` · 质量分 ${ingestResult.quality_score.toFixed(1)} (${ingestResult.grade})` : ''}
        </div>
      )}

      {/* Main Split: Ingest Form (left) + 5D Quality & Quarantine (right) */}
      <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Incremental CSV Ingestion Form */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 lg:col-span-5">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">CSV 增量遥测接入</h3>
            <span className="text-[11px] text-slate-400">
              {canWrite ? '可写入' : '只读账号（禁用写入）'}
            </span>
          </div>

          <form onSubmit={handleIngestSubmit} className="mt-3 space-y-3">
            <div className="grid grid-cols-2 gap-2.5">
              <label className="block text-xs text-slate-300">
                工厂 ID (plant_id)
                <input
                  type="text"
                  required
                  disabled={!canWrite}
                  value={plantIdInput}
                  onChange={e => setPlantIdInput(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-white disabled:opacity-50"
                />
              </label>
              <label className="block text-xs text-slate-300">
                工厂名称 (plant_name)
                <input
                  type="text"
                  disabled={!canWrite}
                  value={plantNameInput}
                  onChange={e => setPlantNameInput(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white disabled:opacity-50"
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex items-center gap-2 text-xs text-slate-300">
                接入模式
                <select
                  disabled={!canWrite}
                  value={mode}
                  onChange={e => setMode(e.target.value as 'incremental' | 'backfill')}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-white disabled:opacity-50"
                >
                  <option value="incremental">incremental（增量防冲突）</option>
                  <option value="backfill">backfill（历史补录覆盖）</option>
                </select>
              </label>
              <label className="flex items-center gap-1.5 text-xs text-slate-300">
                <input
                  type="checkbox"
                  disabled={!canWrite}
                  checked={dryRun}
                  onChange={e => setDryRun(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-950"
                />
                仅预检 (dry_run)
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={loadingSample}
                onClick={() => void handleLoadSampleCsv()}
                className="rounded-lg border border-sky-500/40 bg-sky-500/10 px-3 py-1.5 text-xs text-sky-200 hover:bg-sky-500/20 disabled:opacity-50"
              >
                {loadingSample ? '载入中…' : '载入 24h 示例 CSV'}
              </button>
              <label className="cursor-pointer rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800">
                上传本地 CSV
                <input
                  type="file"
                  accept=".csv,text/csv"
                  disabled={!canWrite}
                  onChange={handleCsvFileChange}
                  className="hidden"
                />
              </label>
            </div>

            <textarea
              rows={8}
              disabled={!canWrite}
              value={csvText}
              onChange={e => setCsvText(e.target.value)}
              placeholder="meter_id,timestamp_utc,kwh,kw,tariff_yuan_per_kwh,temperature_c&#10;M01,2025-05-01T00:00:00Z,120.5,120.5,0.42,18.2"
              className="w-full rounded-xl border border-slate-700 bg-slate-950 p-2.5 font-mono text-[11px] text-slate-200 disabled:opacity-50"
            />

            <button
              type="submit"
              disabled={!canWrite || ingesting || !csvText.trim()}
              className="w-full rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {ingesting ? '正在校验并入库…' : dryRun ? '执行预检校验 (Dry Run)' : '提交增量入库'}
            </button>
          </form>
        </div>

        {/* 5-Dimension Quality Scorecard & Diagnostics */}
        <div className="space-y-4 lg:col-span-7">
          {quality ? (
            <>
              {/* 5D Scorecard */}
              <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-white">
                      5 维数据质量评分卡 · {quality.plant.plant_name}
                    </h3>
                    <p className="text-[11px] text-slate-400">
                      水位线 {fmtTs(quality.watermark_utc)} · 活跃电表 {quality.dimensions.coverage.active_meters} 台 · 干净行{' '}
                      {quality.dimensions.validity.clean_rows}
                    </p>
                  </div>
                  <div className={`rounded-xl border px-3 py-1.5 text-sm font-bold ${GRADE_STYLES[quality.grade]}`}>
                    等级 {quality.grade} · {quality.quality_score.toFixed(1)} 分
                  </div>
                </div>

                <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-5">
                  {[
                    {
                      name: '完整性 (30%)',
                      score: quality.completeness_score,
                      meta: `缺口 ${quality.dimensions.completeness.gap_count} 处 / ${quality.dimensions.completeness.missing_hours_total}h`,
                    },
                    {
                      name: '有效性 (30%)',
                      score: quality.validity_score,
                      meta: `隔离 ${quality.dimensions.validity.quarantined_rows} · 尖峰 ${quality.dimensions.validity.spike_count}`,
                    },
                    {
                      name: '时效性 (15%)',
                      score: quality.timeliness_score,
                      meta: `迟到行 ${quality.dimensions.timeliness.late_arriving_rows}`,
                    },
                    {
                      name: '一致性 (15%)',
                      score: quality.consistency_score,
                      meta: `冲突 ${quality.dimensions.consistency.conflict_rows} · 重复 ${quality.dimensions.consistency.duplicate_rows}`,
                    },
                    {
                      name: '覆盖度 (10%)',
                      score: quality.coverage_score,
                      meta: `${quality.dimensions.coverage.active_meters} 表 · ${quality.dimensions.coverage.total_clean_rows} 行`,
                    },
                  ].map(dim => (
                    <div key={dim.name} className="rounded-xl border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-[11px] text-slate-400">{dim.name}</div>
                      <div className="mt-1 text-base font-bold text-white">{dim.score.toFixed(1)}</div>
                      <ScoreBar score={dim.score} />
                      <div className="mt-1 text-[10px] text-slate-500">{dim.meta}</div>
                    </div>
                  ))}
                </div>

                {/* Gap Windows */}
                {quality.gap_windows.length > 0 && (
                  <div className="mt-4 rounded-xl border border-amber-500/30 bg-amber-950/20 p-3">
                    <div className="text-xs font-semibold text-amber-200">
                      缺失时间窗口（Gap Windows · Top {quality.gap_windows.length}）
                    </div>
                    <ul className="mt-1.5 space-y-1 font-mono text-[11px] text-amber-100/90">
                      {quality.gap_windows.map((g, idx) => (
                        <li key={idx}>
                          {g.meter_id}: {g.start_utc} → {g.end_utc}（缺 {g.missing_hours} 小时）
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>

              {/* Recent Batches Table */}
              <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                <h3 className="mb-2.5 text-sm font-semibold text-white">
                  最近接入批次 · {quality.recent_batches.length}
                </h3>
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[580px] text-left text-xs">
                    <thead className="border-b border-slate-800 text-[11px] text-slate-400">
                      <tr>
                        <th className="py-1.5 pr-2">批次 / 时间</th>
                        <th className="py-1.5 pr-2">模式</th>
                        <th className="py-1.5 pr-2 text-right">新增 / 更新 / 跳过</th>
                        <th className="py-1.5 pr-2 text-right">隔离</th>
                        <th className="py-1.5 text-right">质量分</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {quality.recent_batches.slice(0, 8).map(b => (
                        <tr key={b.batch_id}>
                          <td className="py-1.5 pr-2">
                            <div className="font-mono text-[11px] text-slate-200">{b.batch_id}</div>
                            <div className="text-[10px] text-slate-500">{fmtTs(b.created_at)} · {b.actor}</div>
                          </td>
                          <td className="py-1.5 pr-2 font-mono text-[11px] text-slate-300">{b.mode}</td>
                          <td className="py-1.5 pr-2 text-right font-mono text-[11px] text-slate-200">
                            +{b.inserted_rows} / ~{b.updated_rows} / ={b.unchanged_rows}
                          </td>
                          <td className="py-1.5 pr-2 text-right font-mono text-[11px] text-rose-300">
                            {b.quarantined_rows}
                          </td>
                          <td className="py-1.5 text-right font-mono font-semibold text-emerald-300">
                            {b.quality_score.toFixed(1)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Quarantine Sample Table */}
              <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                <div className="mb-2.5 flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-white">
                    隔离区异常记录样本（Quarantine · {quarantineRows.length} 条）
                  </h3>
                  <span className="text-[11px] text-slate-400">坏数据绝不污染干净遥测库</span>
                </div>
                {quarantineRows.length === 0 ? (
                  <p className="py-4 text-center text-xs text-slate-500">当前工厂隔离区为空，数据质量良好。</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[580px] text-left text-xs">
                      <thead className="border-b border-slate-800 text-[11px] text-slate-400">
                        <tr>
                          <th className="py-1.5 pr-2">行号 / 批次</th>
                          <th className="py-1.5 pr-2">错误码</th>
                          <th className="py-1.5 pr-2">错误说明</th>
                          <th className="py-1.5">原始载荷</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {quarantineRows.slice(0, 15).map((q, idx) => (
                          <tr key={q.id ?? idx} className="align-top">
                            <td className="py-1.5 pr-2 font-mono text-[11px] text-slate-300">
                              #{q.row_number}
                              <div className="text-[10px] text-slate-500">{q.batch_id.slice(0, 14)}</div>
                            </td>
                            <td className="py-1.5 pr-2">
                              <span className="rounded bg-rose-500/15 px-1.5 py-0.5 font-mono text-[10px] text-rose-300">
                                {q.error_code}
                              </span>
                            </td>
                            <td className="py-1.5 pr-2 text-[11px] text-slate-300">{q.error_detail}</td>
                            <td className="py-1.5 font-mono text-[10px] text-slate-400 break-all">
                              {JSON.stringify(q.raw_payload)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-8 text-center text-xs text-slate-400">
              {loadingDetail ? '正在加载质量报告…' : '选择上方工厂或先提交一次 CSV 接入以查看 5 维质量评分卡与隔离区明细。'}
            </div>
          )}
        </div>
      </section>

      {/* Enterprise Telemetry -> Carbon / Shift Analytics -> Portfolio & Uncertainty Closed-Loop */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-white">
              用能画像 · 碳排核算 · 移峰优化闭环
            </h2>
            <p className="text-[11px] text-slate-400">
              基于已入库干净遥测自动计算 24h 日负荷画像、分时电价结构、Scope 2 位置法/边际碳排与移峰节费，并一键桥接 MILP 投资组合与蒙特卡洛压测（设备只读）
            </p>
          </div>
          {analytics && (
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <span className="rounded-full border border-sky-500/40 bg-sky-500/10 px-2.5 py-0.5 text-sky-200">
                {TARIFF_SOURCE_ZH[analytics.summary.tariff_source]}
              </span>
              <span className="font-mono text-slate-400">
                {analytics.plant.plant_name} · {analytics.summary.clean_rows_analyzed} 行 / {analytics.summary.observed_days_count} 天
              </span>
            </div>
          )}
        </div>

        {/* Analytics Parameter Controls */}
        <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-3 sm:grid-cols-3">
          <label className="block text-xs text-slate-300">
            电网区域
            <select
              value={region}
              onChange={e => setRegion(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            >
              {regionOptions.length > 0 ? (
                regionOptions.map(item => (
                  <option key={item.region} value={item.region}>
                    {item.name_zh} ({item.factor_kg_per_kwh.toFixed(4)} kg/kWh)
                  </option>
                ))
              ) : (
                <option value="CN_NATIONAL">中国全国电网平均因子 (0.5703 kg/kWh)</option>
              )}
            </select>
          </label>

          <label className="block text-xs text-slate-300">
            碳价 (¥/tCO2)
            <input
              type="number"
              min={0}
              max={10000}
              step={1}
              value={carbonPriceInput}
              onChange={e => setCarbonPriceInput(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            />
          </label>

          <label className="block text-xs text-slate-300">
            移峰窗口
            <select
              value={blockHours}
              onChange={e => setBlockHours(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            >
              <option value={6}>6 小时</option>
              <option value={8}>8 小时</option>
              <option value={12}>12 小时</option>
              <option value={24}>24 小时</option>
            </select>
          </label>
        </div>

        {analyticsError && (
          <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-xs text-rose-200">
            {analyticsError}
          </div>
        )}

        {!selectedPlantId || selectedCleanRowCount <= 0 ? (
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-6 text-center text-xs text-slate-400">
            选择包含干净遥测行的企业工厂，或先在上方完成一次 CSV 增量入库后，即可自动生成 24h 用能画像、碳排核算与移峰优化闭环。
          </div>
        ) : loadingAnalytics && !analytics ? (
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-6 text-center text-xs text-slate-400">
            正在计算 24 小时用能画像、Scope 2 碳排与移峰方案…
          </div>
        ) : analytics ? (
          <div className="space-y-4">
            {/* 5 KPI Cards */}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                <div className="text-[11px] text-slate-400">日均用电</div>
                <div className="mt-1 text-base font-bold text-white">
                  {fmtNum(analytics.summary.daily_avg_kwh, 1)} <span className="text-xs font-normal text-slate-400">kWh</span>
                </div>
                <div className="text-[10px] text-slate-500">
                  年化 {fmtNum(analytics.summary.annual_est_kwh, 0)} kWh
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                <div className="text-[11px] text-slate-400">日均电费</div>
                <div className="mt-1 text-base font-bold text-sky-300">
                  {fmtYuan(analytics.summary.daily_avg_cost_yuan)}
                </div>
                <div className="text-[10px] text-slate-500">
                  年化 {fmtYuan(analytics.summary.annual_est_cost_yuan)}
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                <div className="text-[11px] text-slate-400">峰值负荷</div>
                <div className="mt-1 text-base font-bold text-white">
                  {fmtNum(analytics.summary.peak_kw, 1)} <span className="text-xs font-normal text-slate-400">kW</span>
                </div>
                <div className="text-[10px] text-slate-400">
                  负荷率 {analytics.summary.load_factor_pct.toFixed(1)}% · 均荷 {fmtNum(analytics.summary.avg_load_kw, 1)} kW
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                <div className="text-[11px] text-slate-400">Scope 2 位置法碳排</div>
                <div className="mt-1 text-base font-bold text-amber-300">
                  {analytics.carbon.location_based_tco2.toFixed(3)}{' '}
                  <span className="text-xs font-normal text-slate-400">tCO2/日</span>
                </div>
                <div className="text-[10px] text-slate-400">
                  年化 {analytics.carbon.annual_location_based_tco2.toFixed(2)} tCO2/年 · {fmtYuan(analytics.carbon.annual_carbon_cost_yuan)}
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                <div className="text-[11px] text-slate-400">最佳移峰节费</div>
                <div className="mt-1 text-base font-bold text-emerald-300">
                  {fmtYuan(analytics.summary.best_shift_daily_saving_yuan)}
                  <span className="text-xs font-normal text-slate-400">/日</span>
                </div>
                <div className="text-[10px] text-emerald-300/80">
                  年化 {fmtYuan(analytics.summary.best_shift_annual_saving_yuan)}/年
                </div>
              </div>
            </div>

            {/* 24h Pure SVG Baseline vs Shift & TOU Chart */}
            <HourlyShiftChart analytics={analytics} selectedScenario={selectedScenario} />

            {/* Peak / Flat / Valley TOU Breakdown Strip */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              {TOU_TIER_META.map(meta => {
                const tier = analytics.tou_breakdown[meta.key];
                return (
                  <div
                    key={meta.key}
                    className="rounded-xl border border-slate-800 bg-slate-950/70 p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${meta.badgeCls}`}>
                        {meta.label} · {tier.hour_count}h
                      </span>
                      <span className="font-mono text-[11px] text-slate-400">
                        均价 ¥{tier.avg_tariff_yuan_per_kwh.toFixed(2)}/kWh
                      </span>
                    </div>
                    <div className="mt-2 flex items-baseline justify-between text-xs">
                      <span className="text-slate-300">
                        用电 <strong className="font-mono text-white">{fmtNum(tier.kwh, 1)}</strong> kWh
                      </span>
                      <span className="font-mono text-[11px] text-slate-400">
                        电量占比 {tier.kwh_share_pct.toFixed(1)}%
                      </span>
                    </div>
                    <ShareBar pct={tier.kwh_share_pct} fill={meta.barFill} />
                    <div className="mt-2 flex items-baseline justify-between text-xs">
                      <span className="text-slate-300">
                        电费 <strong className="font-mono text-white">{fmtYuan(tier.cost_yuan)}</strong>
                      </span>
                      <span className="font-mono text-[11px] text-amber-300">
                        电费占比 {tier.cost_share_pct.toFixed(1)}%
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Shift Scenarios Comparison Table */}
            <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
              <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-semibold text-white">
                  移峰优化方案对比（点击任意方案行可在上方 24h 图表高亮对比）
                </h3>
                <span className="text-[11px] text-slate-400">
                  年运行 {analytics.filters.runs_per_year} 天 · 排放因子 {analytics.carbon.factor_kg_per_kwh.toFixed(4)} kg/kWh
                </span>
              </div>

              {analytics.shift_scenarios.length === 0 ? (
                <p className="py-4 text-center text-xs text-slate-500">当前数据下暂无可行的移峰优化方案。</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[740px] text-left text-xs">
                    <thead className="border-b border-slate-800 text-[11px] text-slate-400">
                      <tr>
                        <th className="py-2 pr-3">方案</th>
                        <th className="py-2 pr-3 text-right">日节费 / 年化节费</th>
                        <th className="py-2 pr-3 text-right">转移电量</th>
                        <th className="py-2 pr-3 text-right">削峰量</th>
                        <th className="py-2 pr-3 text-right">位置法直接减排 (tCO2/年)</th>
                        <th className="py-2 text-right">峰谷边际碳减排 (tCO2/年)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {analytics.shift_scenarios.map(scen => {
                        const isSelected = selectedScenario?.key === scen.key;
                        const isBest = analytics.summary.best_shift_key === scen.key;
                        return (
                          <tr
                            key={scen.key}
                            onClick={() => setSelectedScenarioKey(scen.key)}
                            className={`cursor-pointer transition ${
                              isSelected
                                ? 'bg-emerald-500/15'
                                : 'hover:bg-slate-900/90'
                            }`}
                          >
                            <td className="py-2 pr-3">
                              <button
                                type="button"
                                onClick={e => {
                                  e.stopPropagation();
                                  setSelectedScenarioKey(scen.key);
                                }}
                                className="flex flex-wrap items-center gap-1.5 text-left"
                              >
                                <span className={`font-semibold ${isSelected ? 'text-emerald-200' : 'text-white'}`}>
                                  {scen.label_zh}
                                </span>
                                {isBest && (
                                  <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">
                                    推荐
                                  </span>
                                )}
                                {scen.requires_idle_confirm && (
                                  <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-200">
                                    需停机确认
                                  </span>
                                )}
                              </button>
                            </td>
                            <td className="py-2 pr-3 text-right font-mono">
                              <div className="font-semibold text-emerald-300">
                                {fmtYuan(scen.daily_saving_yuan)}/日
                              </div>
                              <div className="text-[10px] text-slate-400">
                                {fmtYuan(scen.annual_saving_yuan)}/年
                              </div>
                            </td>
                            <td className="py-2 pr-3 text-right font-mono text-slate-200">
                              {fmtNum(scen.shifted_kwh, 1)} kWh
                            </td>
                            <td className="py-2 pr-3 text-right font-mono text-sky-300">
                              {fmtNum(scen.peak_reduction_kw, 1)} kW
                              <div className="text-[10px] text-slate-400">
                                -{scen.peak_reduction_pct.toFixed(1)}%
                              </div>
                            </td>
                            <td className="py-2 pr-3 text-right font-mono text-slate-200">
                              {scen.carbon.annual_location_based_reduction_tco2.toFixed(4)}
                            </td>
                            <td className="py-2 text-right font-mono text-amber-300">
                              {scen.carbon.annual_marginal_grid_reduction_tco2.toFixed(4)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {/* Transparent Carbon Accounting Note */}
              <div className="mt-3 rounded-lg border border-sky-500/25 bg-sky-950/20 px-3 py-2 text-[11px] leading-relaxed text-sky-200/90">
                <strong className="text-sky-200">碳核算口径说明：</strong>
                {analytics.carbon.accounting_note_zh}
              </div>
            </div>

            {/* Anomaly Hours Alert Box */}
            {analytics.anomaly_hours.length > 0 && (
              <div
                role="alert"
                className="rounded-xl border border-amber-500/40 bg-amber-950/30 p-3.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-semibold text-amber-200">
                    异常高负荷时段预警（&gt; 均值 + 2σ · 共 {analytics.anomaly_hours.length} 处）
                  </h3>
                  <span className="text-[11px] text-amber-300/80">建议排查对应时段设备启停与尖峰叠加</span>
                </div>
                <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {analytics.anomaly_hours.map(item => (
                    <div
                      key={item.timestamp_utc}
                      className="rounded-lg border border-amber-500/25 bg-slate-950/70 px-2.5 py-2 text-[11px]"
                    >
                      <div className="font-mono font-semibold text-amber-200">
                        {fmtTs(item.timestamp_utc)}
                      </div>
                      <div className="mt-0.5 text-slate-300">
                        负荷 <span className="font-mono text-white">{fmtNum(item.total_kwh, 1)} kWh</span>（均值{' '}
                        {fmtNum(item.baseline_mean_kwh, 1)} · z={item.z_score.toFixed(2)}σ）
                      </div>
                      <div className="text-[10px] text-slate-400">
                        时段电价 ¥{item.tariff_yuan_per_kwh.toFixed(3)}/kWh
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Two Prominent Closed-Loop Action Buttons */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/30 bg-emerald-950/20 p-3.5">
              <div className="text-xs text-slate-300">
                <div className="font-semibold text-white">决策闭环一键流转</div>
                <div className="text-[11px] text-slate-400">
                  自动将本厂移峰与重点电表提效机会封装为标准候选项目，送入跨厂 MILP 投资组合优化或蒙特卡洛收益压测。
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  disabled={exportingTarget !== null || loadingAnalytics}
                  onClick={() => void handleClosedLoopExport('portfolio')}
                  className="rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {exportingTarget === 'portfolio'
                    ? '正在导入投资组合优化…'
                    : '一键导入跨厂投资组合优化 (MILP)'}
                </button>
                <button
                  type="button"
                  disabled={exportingTarget !== null || loadingAnalytics}
                  onClick={() => void handleClosedLoopExport('uncertainty')}
                  className="rounded-xl border border-sky-400/50 bg-sky-500/20 px-4 py-2 text-xs font-semibold text-sky-100 hover:bg-sky-500/30 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {exportingTarget === 'uncertainty'
                    ? '正在送入不确定性压测…'
                    : '一键送入收益不确定性压测'}
                </button>
              </div>
            </div>
          </div>
        ) : null}
      </section>
    </div>
  );
}

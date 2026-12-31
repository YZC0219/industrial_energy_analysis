import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { ApiError, studioApi } from '../api/client';
import type { ProposalSummary } from '../types/portfolio';
import type {
  UncertaintyItemInput,
  UncertaintyParams,
  UncertaintyResponse,
} from '../types/uncertainty';

interface Props {
  proposals: ProposalSummary[];
  onUnauthorized: () => void;
  externalItems?: UncertaintyItemInput[] | null;
  externalLabel?: string | null;
  onClearExternal?: () => void;
}

const RISK_GRADE_LABELS: Record<'low' | 'medium' | 'high', { label: string; cls: string }> = {
  low: {
    label: '低风险 (Low)',
    cls: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
  },
  medium: {
    label: '中风险 (Medium)',
    cls: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
  },
  high: {
    label: '高风险 (High)',
    cls: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
  },
};

function fmtYuan(value: number | null | undefined): string {
  if (value == null) return '—';
  const sign = value < 0 ? '-' : '';
  return `${sign}¥${Math.abs(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function fmtPct(ratio: number | null | undefined, isAlreadyPct = false): string {
  if (ratio == null) return '—';
  const val = isAlreadyPct ? ratio : ratio * 100;
  return `${val.toFixed(1)}%`;
}

function fmtShock(shock: number): string {
  const pct = Math.round(shock * 100);
  return pct > 0 ? `+${pct}%` : `${pct}%`;
}

export function UncertaintyTab({
  proposals,
  onUnauthorized,
  externalItems,
  externalLabel,
  onClearExternal,
}: Props) {
  const [sourceMode, setSourceMode] = useState<string>('opsd_demo');
  const [tariffVolatility, setTariffVolatility] = useState<number>(0.15);
  const [forecastErrorStd, setForecastErrorStd] = useState<number>(0.1);
  const [forecastBias, setForecastBias] = useState<number>(0.0);
  const [tariffCorrelation, setTariffCorrelation] = useState<number>(0.65);
  const [simulations, setSimulations] = useState<number>(2000);
  const [seed, setSeed] = useState<number>(42);

  const [data, setData] = useState<UncertaintyResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const isExternalMode = Boolean(externalItems && externalItems.length > 0);
  const reqSeqRef = useRef<number>(0);
  const sourceModeRef = useRef<string>(sourceMode);
  sourceModeRef.current = sourceMode;

  const paramsRef = useRef<UncertaintyParams>({
    tariff_volatility: tariffVolatility,
    forecast_error_std: forecastErrorStd,
    forecast_bias: forecastBias,
    tariff_correlation: tariffCorrelation,
    simulations: Math.round(simulations),
    seed: Math.round(seed),
  });
  paramsRef.current = {
    tariff_volatility: tariffVolatility,
    forecast_error_std: forecastErrorStd,
    forecast_bias: forecastBias,
    tariff_correlation: tariffCorrelation,
    simulations: Math.round(simulations),
    seed: Math.round(seed),
  };

  const runAnalysis = useCallback(
    async (targetSource: string, params: UncertaintyParams) => {
      const seq = ++reqSeqRef.current;
      setLoading(true);
      setError(null);
      try {
        const res =
          targetSource === 'opsd_demo'
            ? await studioApi.uncertaintyDemo(params)
            : await studioApi.uncertaintyProposal(targetSource, params);
        if (seq !== reqSeqRef.current) return;
        setData(res);
      } catch (err) {
        if (seq !== reqSeqRef.current) return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(err instanceof Error ? err.message : '运行收益不确定性模拟失败');
      } finally {
        if (seq === reqSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [onUnauthorized],
  );

  const runExternalAnalysis = useCallback(
    async (items: UncertaintyItemInput[], params: UncertaintyParams) => {
      const seq = ++reqSeqRef.current;
      setLoading(true);
      setError(null);
      try {
        const res = await studioApi.uncertaintyAnalyze({
          items,
          ...params,
        });
        if (seq !== reqSeqRef.current) return;
        setData(res);
      } catch (err) {
        if (seq !== reqSeqRef.current) return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(err instanceof Error ? err.message : '运行企业遥测收益不确定性模拟失败');
      } finally {
        if (seq === reqSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [onUnauthorized],
  );

  useEffect(() => {
    if (externalItems && externalItems.length > 0) {
      void runExternalAnalysis(externalItems, paramsRef.current);
    } else {
      void runAnalysis(sourceModeRef.current, paramsRef.current);
    }
  }, [externalItems, runAnalysis, runExternalAnalysis]);

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const currentParams: UncertaintyParams = {
      tariff_volatility: tariffVolatility,
      forecast_error_std: forecastErrorStd,
      forecast_bias: forecastBias,
      tariff_correlation: tariffCorrelation,
      simulations: Math.round(simulations),
      seed: Math.round(seed),
    };
    if (externalItems && externalItems.length > 0) {
      void runExternalAnalysis(externalItems, currentParams);
    } else {
      void runAnalysis(sourceMode, currentParams);
    }
  }

  const stressMatrix = useMemo(() => {
    if (!data) return { tariffShocks: [] as number[], forecastShocks: [] as number[], map: new Map<string, { net_yuan: number; roi_pct: number | null }>() };
    const tSet = new Set<number>();
    const fSet = new Set<number>();
    const map = new Map<string, { net_yuan: number; roi_pct: number | null }>();
    for (const sc of data.stress_scenarios) {
      tSet.add(sc.tariff_shock);
      fSet.add(sc.forecast_shock);
      map.set(`${sc.tariff_shock}|${sc.forecast_shock}`, {
        net_yuan: sc.net_yuan,
        roi_pct: sc.roi_pct,
      });
    }
    return {
      tariffShocks: [...tSet].sort((a, b) => a - b),
      forecastShocks: [...fSet].sort((a, b) => a - b),
      map,
    };
  }, [data]);

  const maxBinShare = useMemo(() => {
    if (!data || !data.histogram.length) return 1;
    return Math.max(...data.histogram.map(b => b.share), 0.01);
  }, [data]);

  const gradeMeta = data ? RISK_GRADE_LABELS[data.risk_grade] : null;

  return (
    <div className="space-y-5">
      {/* Scope & Simulation Disclaimer Banner */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-indigo-500/30 bg-indigo-950/30 px-4 py-2.5 text-xs text-indigo-200">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-full border border-indigo-400/40 bg-indigo-500/20 px-2.5 py-0.5 text-[11px] font-semibold text-indigo-200">
            is_simulation = true
          </span>
          <span>模拟分析口径（is_simulation=true），独立于确定性预期与 M&amp;V 实测，不控制现场设备。</span>
        </div>
        {data && (
          <span className="font-mono text-[11px] text-indigo-300">
            N={data.simulations} · seed={data.seed}
          </span>
        )}
      </div>

      {/* External Enterprise Closed-Loop Source Banner */}
      {isExternalMode && externalItems && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-emerald-500/40 bg-emerald-950/40 px-4 py-2.5 text-xs text-emerald-200"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-full border border-emerald-400/40 bg-emerald-500/20 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-200">
              企业遥测闭环
            </span>
            <span>
              当前分析来源：{externalLabel || '企业遥测候选组合'}（企业遥测闭环导入）· 共 {externalItems.length} 项候选方案
            </span>
          </div>
          {onClearExternal && (
            <button
              type="button"
              onClick={onClearExternal}
              className="rounded-lg border border-emerald-400/40 bg-emerald-500/15 px-3 py-1 text-[11px] font-medium text-emerald-100 hover:bg-emerald-500/25"
            >
              切回 OPSD / 已立项方案
            </button>
          )}
        </div>
      )}

      {/* Parameter Form */}
      <form
        onSubmit={handleSubmit}
        className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 space-y-3"
      >
        <div className="flex flex-wrap items-end justify-between gap-3">
          <label className="min-w-[240px] flex-1 block text-xs text-slate-300">
            分析对象（OPSD 默认组合 / 已保存立项）
            <select
              value={sourceMode}
              disabled={isExternalMode}
              onChange={e => setSourceMode(e.target.value)}
              className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
            >
              <option value="opsd_demo">德国三厂冻结最优组合（OPSD Demo）</option>
              {proposals.map(p => (
                <option key={p.id} value={p.id}>
                  立项：{p.title} · {p.status} · v{p.revision}（{fmtYuan(p.total_net_yuan)}）
                </option>
              ))}
            </select>
          </label>
          <button
            type="submit"
            disabled={loading}
            className="rounded-xl bg-emerald-500 px-5 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
          >
            {loading ? '蒙特卡洛模拟中…' : '运行不确定性与压力测试'}
          </button>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <label className="block text-xs text-slate-300">
            电价波动率 (0–1)
            <input
              type="number"
              step="0.01"
              min={0}
              max={1}
              value={tariffVolatility}
              onChange={e => setTariffVolatility(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            />
          </label>
          <label className="block text-xs text-slate-300">
            预测误差 σ (0–1)
            <input
              type="number"
              step="0.01"
              min={0}
              max={1}
              value={forecastErrorStd}
              onChange={e => setForecastErrorStd(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            />
          </label>
          <label className="block text-xs text-slate-300">
            预测偏差 (-0.5–0.5)
            <input
              type="number"
              step="0.01"
              min={-0.5}
              max={0.5}
              value={forecastBias}
              onChange={e => setForecastBias(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            />
          </label>
          <label className="block text-xs text-slate-300">
            跨厂电价相关性 ρ
            <input
              type="number"
              step="0.05"
              min={0}
              max={1}
              value={tariffCorrelation}
              onChange={e => setTariffCorrelation(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            />
          </label>
          <label className="block text-xs text-slate-300">
            模拟次数 (100–10000)
            <input
              type="number"
              step={100}
              min={100}
              max={10000}
              value={simulations}
              onChange={e => setSimulations(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            />
          </label>
          <label className="block text-xs text-slate-300">
            随机种子 (seed)
            <input
              type="number"
              step={1}
              value={seed}
              onChange={e => setSeed(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
            />
          </label>
        </div>
      </form>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-xs text-rose-200">
          {error}
        </div>
      )}

      {data && (
        <>
          {/* KPI Cards */}
          <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-[11px] text-slate-400">确定性净收益</div>
              <div className="mt-1 text-base font-bold text-white">{fmtYuan(data.deterministic_net_yuan)}</div>
              <div className="text-[10px] text-slate-500">投入 {fmtYuan(data.total_upfront_yuan)}</div>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-[11px] text-slate-400">模拟均值 / 标准差</div>
              <div className="mt-1 text-base font-bold text-emerald-300">{fmtYuan(data.mean_net_yuan)}</div>
              <div className="text-[10px] text-slate-500">σ = {fmtYuan(data.std_net_yuan)}</div>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-[11px] text-slate-400">分位数 P10 / P50 / P90</div>
              <div className="mt-1 text-sm font-bold text-sky-300">
                {fmtYuan(data.p50_net_yuan)}
              </div>
              <div className="text-[10px] text-slate-400">
                P10 {fmtYuan(data.p10_net_yuan)} · P90 {fmtYuan(data.p90_net_yuan)}
              </div>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-[11px] text-slate-400">CVaR90 (尾部均值)</div>
              <div className={`mt-1 text-base font-bold ${data.cvar90_net_yuan >= 0 ? 'text-amber-300' : 'text-rose-300'}`}>
                {fmtYuan(data.cvar90_net_yuan)}
              </div>
              <div className="text-[10px] text-slate-500">
                正收益概率 {fmtPct(data.prob_positive_net)}
              </div>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-[11px] text-slate-400">风险等级 / 盈亏平衡电价冲击</div>
              <div className="mt-1 flex items-center gap-1.5">
                {gradeMeta && (
                  <span className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${gradeMeta.cls}`}>
                    {gradeMeta.label}
                  </span>
                )}
              </div>
              <div className="mt-1 text-[10px] text-slate-400">
                盈亏平衡冲击：
                <span className="font-mono text-slate-200">
                  {data.break_even_tariff_shock_pct != null
                    ? `${data.break_even_tariff_shock_pct > 0 ? '+' : ''}${data.break_even_tariff_shock_pct.toFixed(1)}%`
                    : '超出 -100%（高安全垫）'}
                </span>
              </div>
            </div>
          </section>

          {/* 12-Bin Histogram & 7x3 Stress Matrix */}
          <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* 12-bin SVG Histogram */}
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 lg:col-span-6">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white">模拟净收益分布直方图（12 区间）</h2>
                <span className="text-[11px] text-slate-400">
                  跑赢确定性概率 {fmtPct(data.prob_beat_deterministic)}
                </span>
              </div>
              <svg
                viewBox="0 0 480 200"
                className="h-52 w-full"
                role="img"
                aria-label="模拟净收益分布直方图"
              >
                {data.histogram.map((bin, idx) => {
                  const barW = 32;
                  const gap = 7;
                  const x = 10 + idx * (barW + gap);
                  const maxH = 148;
                  const h = Math.max(2, (bin.share / maxBinShare) * maxH);
                  const y = 165 - h;
                  const isNeg = bin.bin_high < 0;
                  const fill = isNeg ? '#f43f5e' : bin.bin_low < 0 ? '#f59e0b' : '#10b981';
                  return (
                    <g key={idx}>
                      <rect
                        x={x}
                        y={y}
                        width={barW}
                        height={h}
                        rx={3}
                        fill={fill}
                        fillOpacity={0.85}
                      >
                        <title>
                          {`${fmtYuan(bin.bin_low)} ~ ${fmtYuan(bin.bin_high)}: ${bin.count} 次 (${fmtPct(bin.share)})`}
                        </title>
                      </rect>
                      <text
                        x={x + barW / 2}
                        y={y - 4}
                        textAnchor="middle"
                        className="fill-slate-400 text-[8px]"
                      >
                        {bin.share >= 0.02 ? `${Math.round(bin.share * 100)}%` : ''}
                      </text>
                      {idx % 3 === 0 || idx === data.histogram.length - 1 ? (
                        <text
                          x={x + barW / 2}
                          y={184}
                          textAnchor="middle"
                          className="fill-slate-400 text-[8px]"
                        >
                          {Math.round(bin.bin_low)}
                        </text>
                      ) : null}
                    </g>
                  );
                })}
              </svg>
              <div className="mt-1 flex items-center justify-between text-[11px] text-slate-400">
                <span>P05: {fmtYuan(data.p05_net_yuan)}</span>
                <span>下行风险 (Det - P10): {fmtYuan(data.downside_risk_yuan)}</span>
                <span>P95: {fmtYuan(data.p95_net_yuan)}</span>
              </div>
            </div>

            {/* 7x3 Stress Matrix */}
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 lg:col-span-6">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white">7 × 3 联合压力测试矩阵</h2>
                <span className="text-[11px] text-slate-400">行：电价冲击 · 列：预测误差冲击</span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 text-[11px] text-slate-400">
                    <tr>
                      <th className="py-1.5 pr-2">电价冲击 \ 预测冲击</th>
                      {stressMatrix.forecastShocks.map(fs => (
                        <th key={fs} className="py-1.5 px-2 text-right font-mono">
                          {fmtShock(fs)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {stressMatrix.tariffShocks.map(ts => (
                      <tr key={ts}>
                        <td className="py-1.5 pr-2 font-mono text-[11px] text-slate-300">
                          {fmtShock(ts)}
                        </td>
                        {stressMatrix.forecastShocks.map(fs => {
                          const cell = stressMatrix.map.get(`${ts}|${fs}`);
                          const net = cell?.net_yuan ?? 0;
                          const cls =
                            net < 0
                              ? 'bg-rose-500/15 text-rose-300'
                              : net < data.deterministic_net_yuan * 0.7
                                ? 'bg-amber-500/10 text-amber-200'
                                : 'bg-emerald-500/10 text-emerald-300';
                          return (
                            <td key={fs} className={`py-1.5 px-2 text-right font-mono ${cls}`}>
                              <div>{fmtYuan(cell?.net_yuan)}</div>
                              {cell?.roi_pct != null && (
                                <div className="text-[10px] opacity-75">ROI {cell.roi_pct}%</div>
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>

          {/* Per-Project Variance Contribution Table */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-white">
                分项目风险方差贡献排名（共 {data.project_contributions.length} 项）
              </h2>
              <span className="text-[11px] text-slate-400">按方差贡献占比降序排列</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[680px] text-left text-xs">
                <thead className="border-b border-slate-800 text-[11px] text-slate-400">
                  <tr>
                    <th className="py-2 pr-3">工厂 / 项目</th>
                    <th className="py-2 pr-3 text-right">方差贡献</th>
                    <th className="py-2 pr-3 text-right">确定性净收益</th>
                    <th className="py-2 pr-3 text-right">模拟均值</th>
                    <th className="py-2 pr-3 text-right">标准差 σ</th>
                    <th className="py-2 pr-3 text-right">P10 ~ P90</th>
                    <th className="py-2 text-right">正收益概率</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {data.project_contributions.map(item => (
                    <tr key={item.id}>
                      <td className="py-2 pr-3">
                        <div className="font-semibold text-white">{item.title}</div>
                        <div className="font-mono text-[10px] text-slate-400">{item.site} · {item.id}</div>
                      </td>
                      <td className="py-2 pr-3 text-right font-mono font-semibold text-amber-300">
                        {item.variance_share_pct.toFixed(2)}%
                      </td>
                      <td className="py-2 pr-3 text-right font-mono text-slate-200">
                        {fmtYuan(item.deterministic_net_yuan)}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono text-emerald-300">
                        {fmtYuan(item.mean_net_yuan)}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono text-slate-300">
                        {fmtYuan(item.std_net_yuan)}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono text-[11px] text-slate-300">
                        {fmtYuan(item.p10_net_yuan)} ~ {fmtYuan(item.p90_net_yuan)}
                      </td>
                      <td className="py-2 text-right font-mono text-sky-300">
                        {fmtPct(item.prob_positive_net)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}

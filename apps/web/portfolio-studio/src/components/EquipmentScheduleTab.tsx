import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import { ApiError, studioApi } from '../api/client';
import type {
  EquipmentDemoResponse,
  EquipmentScheduleInputs,
  EquipmentSimulateResponse,
} from '../types/equipment';

interface Props {
  onUnauthorized: () => void;
}

interface EquipmentFormRow {
  minRate: string;
  minDown: string;
  maintenanceHours: string;
}

const EQUIP_LABELS: Record<string, string> = {
  heat: '热处理炉 (上游)',
  machine: '精加工机 (下游)',
};

const SERIES_COLORS = ['#34d399', '#38bdf8', '#a78bfa', '#fb7185', '#fbbf24'];

function fmtYuan(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtNum(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function initFormRows(inputs: EquipmentScheduleInputs): Record<string, EquipmentFormRow> {
  const rows: Record<string, EquipmentFormRow> = {};
  for (const spec of inputs.equipment) {
    rows[spec.id] = {
      minRate: String(spec.min_rate ?? 0),
      minDown: String(spec.min_down ?? 0),
      maintenanceHours: (spec.maintenance_hours ?? []).join(','),
    };
  }
  return rows;
}

function parseMaintenanceHours(raw: string, equipId: string): number[] {
  const trimmed = raw.trim();
  if (!trimmed) return [];
  const tokens = trimmed.split(/\s*[,，]\s*/).filter(Boolean);
  const hours: number[] = [];
  for (const tok of tokens) {
    if (!/^\d+$/.test(tok)) {
      throw new Error(`设备 ${equipId} 检修小时 "${tok}" 格式错误，请使用逗号分隔 0–23 的整数`);
    }
    const h = Number(tok);
    if (!Number.isInteger(h) || h < 0 || h > 23) {
      throw new Error(`设备 ${equipId} 检修小时 ${tok} 超出 0–23 范围`);
    }
    hours.push(h);
  }
  return [...new Set(hours)].sort((a, b) => a - b);
}

function countStops(on: number[]): number {
  let stops = 0;
  for (let h = 1; h < on.length; h += 1) {
    if (on[h - 1] === 1 && on[h] === 0) stops += 1;
  }
  if (on.length > 0 && on[on.length - 1] === 1) stops += 1;
  return stops;
}

function countBaselineStarts(on: number[]): number {
  let starts = 0;
  for (let h = 0; h < on.length; h += 1) {
    if (on[h] === 1 && (h === 0 || on[h - 1] === 0)) starts += 1;
  }
  return starts;
}

export function EquipmentScheduleTab({ onUnauthorized }: Props) {
  const [demo, setDemo] = useState<EquipmentDemoResponse | null>(null);
  const [activeInputs, setActiveInputs] = useState<EquipmentScheduleInputs | null>(null);
  const [siteLimitInput, setSiteLimitInput] = useState<string>('320');
  const [formRows, setFormRows] = useState<Record<string, EquipmentFormRow>>({});
  const [result, setResult] = useState<EquipmentSimulateResponse | null>(null);
  const [chartMode, setChartMode] = useState<'power' | 'units'>('power');
  const [loading, setLoading] = useState(true);
  const [solving, setSolving] = useState(false);
  const [warning, setWarning] = useState<string | null>(null);

  const runSimulation = useCallback(
    async (payload: EquipmentScheduleInputs) => {
      setSolving(true);
      setWarning(null);
      try {
        const res = await studioApi.equipmentSimulate(payload);
        setActiveInputs(payload);
        setResult(res);
        if (!res.constraints_reconciled) {
          setWarning('排程已返回，但约束核验标志未通过，请复核输入边界。');
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setResult(null);
        setWarning(err instanceof Error ? err.message : 'MILP 排程求解失败或约束不可行');
      } finally {
        setSolving(false);
      }
    },
    [onUnauthorized],
  );

  const loadDemoAndSolve = useCallback(async () => {
    setLoading(true);
    setWarning(null);
    try {
      const demoData = await studioApi.equipmentDemo();
      setDemo(demoData);
      setSiteLimitInput(String(demoData.inputs.site_limit_kw));
      setFormRows(initFormRows(demoData.inputs));
      setActiveInputs(demoData.inputs);
      await runSimulation(demoData.inputs);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setWarning(err instanceof Error ? err.message : '无法载入设备排程示例');
    } finally {
      setLoading(false);
    }
  }, [onUnauthorized, runSimulation]);

  useEffect(() => {
    void loadDemoAndSolve();
  }, [loadDemoAndSolve]);

  function updateRow(equipId: string, field: keyof EquipmentFormRow, value: string) {
    setFormRows(prev => ({
      ...prev,
      [equipId]: {
        ...(prev[equipId] ?? { minRate: '0', minDown: '0', maintenanceHours: '' }),
        [field]: value,
      },
    }));
  }

  function handleSolveSubmit(e: FormEvent) {
    e.preventDefault();
    if (!demo) return;
    setWarning(null);
    try {
      const parsedLimit = Number(siteLimitInput);
      if (!Number.isFinite(parsedLimit) || parsedLimit <= 0) {
        throw new Error('全厂功率上限必须是大于 0 的有效数字');
      }
      const nextEquipment = demo.inputs.equipment.map(spec => {
        const row = formRows[spec.id] ?? { minRate: '0', minDown: '0', maintenanceHours: '' };
        const minRate = Number(row.minRate.trim() === '' ? '0' : row.minRate);
        if (!Number.isFinite(minRate) || minRate < 0) {
          throw new Error(`设备 ${spec.id} 的最低开机产量必须为非负数字`);
        }
        const minDownRaw = row.minDown.trim() === '' ? '0' : row.minDown;
        const minDown = Number(minDownRaw);
        if (!/^\d+$/.test(minDownRaw) || !Number.isInteger(minDown) || minDown < 0 || minDown > 23) {
          throw new Error(`设备 ${spec.id} 的最短停机小时必须为 0–23 的整数`);
        }
        const maintenanceHours = parseMaintenanceHours(row.maintenanceHours, spec.id);
        return {
          id: spec.id,
          rate: spec.rate,
          kwh_per_unit: spec.kwh_per_unit,
          on_kw: spec.on_kw,
          startup_cost: spec.startup_cost,
          demand: spec.demand,
          ramp: spec.ramp,
          min_up: spec.min_up,
          max_starts: spec.max_starts,
          min_rate: minRate,
          min_down: minDown,
          maintenance_hours: maintenanceHours,
          baseline_units: [...spec.baseline_units],
          baseline_on: [...spec.baseline_on],
        };
      });
      const payload: EquipmentScheduleInputs = {
        prices: [...demo.inputs.prices],
        base_kw: [...demo.inputs.base_kw],
        site_limit_kw: parsedLimit,
        equipment: nextEquipment,
        ...(demo.inputs.precedence ? { precedence: demo.inputs.precedence.map(p => [p[0], p[1]] as [string, string]) } : {}),
      };
      void runSimulation(payload);
    } catch (err) {
      setWarning(err instanceof Error ? err.message : '参数校验失败');
    }
  }

  const metrics = useMemo(() => {
    if (!activeInputs || !result) return null;
    const byId = new Map(result.schedules.map(s => [s.id, s]));
    const baselineKw = activeInputs.base_kw.map((base, h) => {
      let kw = base;
      for (const spec of activeInputs.equipment) {
        kw += spec.baseline_units[h] * spec.kwh_per_unit + spec.baseline_on[h] * spec.on_kw;
      }
      return kw;
    });
    const optimizedKw = activeInputs.base_kw.map((base, h) => {
      let kw = base;
      for (const spec of activeInputs.equipment) {
        const sched = byId.get(spec.id);
        if (sched) {
          kw += sched.units[h] * spec.kwh_per_unit + sched.on[h] * spec.on_kw;
        }
      }
      return kw;
    });
    const equipStats = activeInputs.equipment.map(spec => {
      const sched = byId.get(spec.id);
      const starts = sched ? sched.starts.reduce((a, b) => a + b, 0) : 0;
      const stops = sched ? countStops(sched.on) : 0;
      const baseStarts = countBaselineStarts(spec.baseline_on);
      return { id: spec.id, starts, stops, baseStarts };
    });
    const totalStarts = equipStats.reduce((a, b) => a + b.starts, 0);
    const totalStops = equipStats.reduce((a, b) => a + b.stops, 0);
    const totalBaseStarts = equipStats.reduce((a, b) => a + b.baseStarts, 0);
    const maintHoursUnion = new Set<number>();
    for (const spec of activeInputs.equipment) {
      for (const h of spec.maintenance_hours ?? []) maintHoursUnion.add(h);
    }
    const savingPct =
      result.baseline_cost_yuan > 0
        ? (result.daily_saving_yuan / result.baseline_cost_yuan) * 100
        : 0;

    return {
      byId,
      baselineKw,
      optimizedKw,
      equipStats,
      totalStarts,
      totalStops,
      totalBaseStarts,
      maintHoursUnion,
      savingPct,
    };
  }, [activeInputs, result]);

  // SVG chart dimensions (pure attributes, zero inline CSS styles for strict CSP compliance)
  const svgW = 760;
  const svgH = 270;
  const padL = 52;
  const padR = 52;
  const padT = 22;
  const padB = 32;
  const plotW = svgW - padL - padR;
  const plotH = svgH - padT - padB;
  const slotW = plotW / 24;

  const chartGeom = useMemo(() => {
    if (!activeInputs || !result || !metrics) return null;
    const maxPrice = Math.max(...activeInputs.prices, 0.2) * 1.15;
    const maxKw = Math.max(
      activeInputs.site_limit_kw * 1.08,
      ...metrics.baselineKw,
      ...metrics.optimizedKw,
      10,
    );
    const hourlyTotalUnits = Array.from({ length: 24 }, (_, h) =>
      result.schedules.reduce((sum, s) => sum + (s.units[h] ?? 0), 0),
    );
    const maxUnits = Math.max(...hourlyTotalUnits, 5) * 1.15;

    const yKw = (kw: number) => padT + plotH - (kw / maxKw) * plotH;
    const yUnits = (u: number) => padT + plotH - (u / maxUnits) * plotH;
    const yPrice = (p: number) => padT + plotH - (p / maxPrice) * plotH;
    const xCenter = (h: number) => padL + h * slotW + slotW / 2;

    const pricePolyline = activeInputs.prices
      .map((p, h) => `${xCenter(h).toFixed(1)},${yPrice(p).toFixed(1)}`)
      .join(' ');

    return { maxPrice, maxKw, maxUnits, yKw, yUnits, yPrice, xCenter, pricePolyline };
  }, [activeInputs, metrics, plotH, result, slotW]);

  return (
    <div className="space-y-5">
      {/* Top disclaimer & mode strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/70 px-4 py-3 text-xs">
        <div>
          <span className="font-semibold text-white">单日设备级 MILP 排程仿真</span>
          <span className="ml-2 text-slate-400">
            连续小时产量 + 二元启停 + 工序先后流转（heat → machine）· 模拟四时段电价 · 仅排程试算不控制现场设备
          </span>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded-full border border-sky-500/40 bg-sky-500/10 px-2.5 py-0.5 text-[11px] text-sky-300">
            只读仿真 · device_control: false
          </span>
          <button
            type="button"
            onClick={() => void loadDemoAndSolve()}
            disabled={loading || solving}
            className="rounded-lg border border-slate-700 px-3 py-1 text-xs text-slate-300 hover:bg-slate-800 disabled:opacity-50"
          >
            重置示例
          </button>
        </div>
      </div>

      {/* Infeasible / constraint conflict warning */}
      {warning && (
        <div
          role="alert"
          className="rounded-2xl border border-rose-500/50 bg-rose-950/70 px-4 py-3 text-sm text-rose-100"
        >
          <div className="font-semibold text-rose-200">排程不可行或约束冲突警告</div>
          <p className="mt-1 text-xs text-rose-100/90">{warning}</p>
          <p className="mt-1 text-[11px] text-rose-300/80">
            提示：min_rate 不能超过设备产能或爬坡上限；检修小时必须避开基线开机时段（否则基线校验无法通过）；若停机时间过长导致无法完成当日总产量需求，MILP 将无可行解。
          </p>
        </div>
      )}

      {/* Controls & KPIs */}
      <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <form
          onSubmit={handleSolveSubmit}
          noValidate
          className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/70 p-4 lg:col-span-5"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-white">设备约束参数设置</h2>
            <label className="flex items-center gap-2 text-xs text-slate-300">
              <span>全厂功率上限 (kW)</span>
              <input
                type="number"
                step="1"
                min={1}
                aria-label="全厂功率上限 (kW)"
                value={siteLimitInput}
                onChange={e => setSiteLimitInput(e.target.value)}
                className="w-24 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-white"
              />
            </label>
          </div>

          {loading && !demo ? (
            <p className="py-6 text-center text-xs text-slate-400">正在载入设备 MILP 示例参数…</p>
          ) : (
            <div className="space-y-3">
              {(demo?.inputs.equipment ?? []).map(spec => {
                const row = formRows[spec.id] ?? { minRate: '0', minDown: '0', maintenanceHours: '' };
                const baseActive = spec.baseline_on
                  .map((v, idx) => (v === 1 ? String(idx).padStart(2, '0') : null))
                  .filter((v): v is string => v !== null);
                return (
                  <fieldset
                    key={spec.id}
                    className="space-y-2.5 rounded-xl border border-slate-800 bg-slate-950/70 p-3"
                  >
                    <legend className="px-1.5 text-xs font-semibold text-emerald-300">
                      {spec.id} · {EQUIP_LABELS[spec.id] ?? '工业设备'}
                    </legend>
                    <div className="text-[11px] text-slate-400">
                      产能上限 {spec.rate} · 爬坡上限 {spec.ramp} · 日需求 {spec.demand} · 最短开机 {spec.min_up}h · 最多启动 {spec.max_starts} 次
                    </div>
                    <div className="text-[11px] text-slate-500">
                      基线开机时段：{baseActive.length ? `${baseActive[0]}:00–${baseActive[baseActive.length - 1]}:00 (${baseActive.join(',')})` : '无'}
                    </div>
                    <div className="grid grid-cols-2 gap-2.5">
                      <label className="block text-xs text-slate-300">
                        最低开机产量 (min_rate)
                        <input
                          type="number"
                          step="any"
                          min={0}
                          aria-label={`${spec.id} min_rate`}
                          value={row.minRate}
                          onChange={e => updateRow(spec.id, 'minRate', e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                        />
                      </label>
                      <label className="block text-xs text-slate-300">
                        最短停机小时 (min_down)
                        <input
                          type="number"
                          step="1"
                          min={0}
                          max={23}
                          aria-label={`${spec.id} min_down`}
                          value={row.minDown}
                          onChange={e => updateRow(spec.id, 'minDown', e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                        />
                      </label>
                    </div>
                    <label className="block text-xs text-slate-300">
                      强制检修小时 (maintenance_hours，0–23 逗号分隔)
                      <input
                        type="text"
                        aria-label={`${spec.id} maintenance_hours`}
                        placeholder="例如 0,1,5（需避开基线开机时段）"
                        value={row.maintenanceHours}
                        onChange={e => updateRow(spec.id, 'maintenanceHours', e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white placeholder:text-slate-500"
                      />
                    </label>
                  </fieldset>
                );
              })}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <span className="text-[11px] text-slate-400">
              工序约束：{(demo?.inputs.precedence ?? []).map(([u, d]) => `${u} → ${d}`).join('，') || '无'}
            </span>
            <button
              type="submit"
              disabled={loading || solving || !demo}
              className="rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            >
              {solving ? 'MILP 求解中…' : '重新求解 MILP 排程'}
            </button>
          </div>
        </form>

        {/* KPI Cards + 24-hour SVG Chart */}
        <div className="space-y-4 lg:col-span-7">
          {result && metrics ? (
            <>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3">
                  <div className="text-xs text-slate-400">基线排程成本</div>
                  <div className="mt-1 text-lg font-bold text-slate-200">{fmtYuan(result.baseline_cost_yuan)}</div>
                  <div className="text-[11px] text-slate-500">基线峰值 {fmtNum(result.baseline_peak_kw)} kW</div>
                </div>
                <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3">
                  <div className="text-xs text-slate-400">MILP 优化成本</div>
                  <div className="mt-1 text-lg font-bold text-white">{fmtYuan(result.optimized_cost_yuan)}</div>
                  <div className="text-[11px] text-slate-500">优化峰值 {fmtNum(result.optimized_peak_kw)} kW</div>
                </div>
                <div className="rounded-2xl border border-emerald-500/30 bg-slate-900/70 p-3">
                  <div className="text-xs text-slate-400">单日模拟省费（非实测）</div>
                  <div className="mt-1 text-lg font-bold text-emerald-300">{fmtYuan(result.daily_saving_yuan)}</div>
                  <div className="text-[11px] text-slate-500">
                    降幅 {fmtNum(metrics.savingPct)}% · Gap {(result.mip_gap * 100).toFixed(4)}%
                  </div>
                </div>
                <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3">
                  <div className="text-xs text-slate-400">启停次数（启动 / 停机）</div>
                  <div className="mt-1 text-lg font-bold text-sky-300">
                    {metrics.totalStarts} / {metrics.totalStops} 次
                  </div>
                  <div className="text-[11px] text-slate-500">
                    {metrics.equipStats.map(s => `${s.id}:${s.starts}`).join(' · ')} (基线 {metrics.totalBaseStarts})
                  </div>
                </div>
              </div>

              {/* 24-hour SVG Bar + Tariff Line Chart */}
              {activeInputs && chartGeom && (
                <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-semibold text-white">24 小时功率 / 产量与分时电价曲线</h3>
                      <p className="text-[11px] text-slate-400">
                        左轴：{chartMode === 'power' ? '全厂小时总功率 (kW)' : '优化小时产量 (单位)'} · 右轴：模拟分时电价 (元/kWh)
                      </p>
                    </div>
                    <div className="flex gap-1.5 text-xs">
                      <button
                        type="button"
                        onClick={() => setChartMode('power')}
                        className={`rounded-lg border px-2.5 py-1 ${
                          chartMode === 'power'
                            ? 'border-emerald-500 bg-emerald-500/15 font-semibold text-emerald-200'
                            : 'border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200'
                        }`}
                      >
                        功率 vs 电价
                      </button>
                      <button
                        type="button"
                        onClick={() => setChartMode('units')}
                        className={`rounded-lg border px-2.5 py-1 ${
                          chartMode === 'units'
                            ? 'border-emerald-500 bg-emerald-500/15 font-semibold text-emerald-200'
                            : 'border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200'
                        }`}
                      >
                        产量 vs 电价
                      </button>
                    </div>
                  </div>

                  {/* Legend */}
                  <div className="mb-2 flex flex-wrap items-center gap-3 text-[11px] text-slate-300">
                    {chartMode === 'power' ? (
                      <>
                        <span className="inline-flex items-center gap-1.5">
                          <span className="inline-block h-2.5 w-2.5 rounded-xs bg-slate-500" />
                          基线负荷 (kW)
                        </span>
                        <span className="inline-flex items-center gap-1.5">
                          <span className="inline-block h-2.5 w-2.5 rounded-xs bg-emerald-500" />
                          优化负荷 (kW)
                        </span>
                        <span className="inline-flex items-center gap-1.5">
                          <span className="inline-block h-0.5 w-4 bg-rose-400" />
                          功率上限 ({activeInputs.site_limit_kw} kW)
                        </span>
                      </>
                    ) : (
                      activeInputs.equipment.map((spec, idx) => (
                        <span key={spec.id} className="inline-flex items-center gap-1.5">
                          <span
                            className={`inline-block h-2.5 w-2.5 rounded-xs ${
                              idx === 0 ? 'bg-emerald-400' : idx === 1 ? 'bg-sky-400' : 'bg-violet-400'
                            }`}
                          />
                          {spec.id} 产量
                        </span>
                      ))
                    )}
                    <span className="inline-flex items-center gap-1.5">
                      <span className="inline-block h-0.5 w-4 bg-amber-400" />
                      分时电价 (元/kWh)
                    </span>
                    {metrics.maintHoursUnion.size > 0 && (
                      <span className="inline-flex items-center gap-1.5 text-rose-300">
                        <span className="inline-block h-2.5 w-2.5 rounded-xs bg-rose-900/80 ring-1 ring-rose-500/50" />
                        检修窗口
                      </span>
                    )}
                  </div>

                  <svg
                    viewBox={`0 0 ${svgW} ${svgH}`}
                    role="img"
                    aria-label="24 小时设备排程功率产量与分时电价图"
                    className="h-64 w-full rounded-xl bg-slate-950/85"
                  >
                    {/* Horizontal gridlines */}
                    {[0, 0.25, 0.5, 0.75, 1].map(frac => {
                      const y = padT + plotH * (1 - frac);
                      const leftVal = chartMode === 'power' ? chartGeom.maxKw * frac : chartGeom.maxUnits * frac;
                      const rightVal = chartGeom.maxPrice * frac;
                      return (
                        <g key={`grid-${frac}`}>
                          <line
                            x1={padL}
                            y1={y.toFixed(1)}
                            x2={svgW - padR}
                            y2={y.toFixed(1)}
                            stroke="#1e293b"
                            strokeWidth="1"
                          />
                          <text x={padL - 6} y={(y + 3).toFixed(1)} textAnchor="end" fill="#94a3b8" fontSize="10">
                            {leftVal.toFixed(0)}
                          </text>
                          <text
                            x={svgW - padR + 6}
                            y={(y + 3).toFixed(1)}
                            textAnchor="start"
                            fill="#fbbf24"
                            fontSize="10"
                          >
                            {rightVal.toFixed(2)}
                          </text>
                        </g>
                      );
                    })}

                    {/* Axes */}
                    <line x1={padL} y1={padT} x2={padL} y2={padT + plotH} stroke="#334155" strokeWidth="1" />
                    <line
                      x1={svgW - padR}
                      y1={padT}
                      x2={svgW - padR}
                      y2={padT + plotH}
                      stroke="#334155"
                      strokeWidth="1"
                    />
                    <line
                      x1={padL}
                      y1={padT + plotH}
                      x2={svgW - padR}
                      y2={padT + plotH}
                      stroke="#334155"
                      strokeWidth="1"
                    />

                    {/* Maintenance background highlight + Bars */}
                    {Array.from({ length: 24 }, (_, h) => {
                      const slotX = padL + h * slotW;
                      const isMaint = metrics.maintHoursUnion.has(h);
                      if (chartMode === 'power') {
                        const baseVal = metrics.baselineKw[h];
                        const optVal = metrics.optimizedKw[h];
                        const baseY = chartGeom.yKw(baseVal);
                        const optY = chartGeom.yKw(optVal);
                        const barW = Math.max(4, slotW * 0.36);
                        return (
                          <g key={`hour-p-${h}`}>
                            {isMaint && (
                              <rect
                                x={slotX.toFixed(1)}
                                y={padT}
                                width={slotW.toFixed(1)}
                                height={plotH}
                                fill="#991b1b"
                                fillOpacity="0.22"
                              />
                            )}
                            <rect
                              x={(slotX + slotW * 0.1).toFixed(1)}
                              y={baseY.toFixed(1)}
                              width={barW.toFixed(1)}
                              height={Math.max(0, padT + plotH - baseY).toFixed(1)}
                              fill="#64748b"
                              fillOpacity="0.7"
                              rx="1.5"
                            />
                            <rect
                              x={(slotX + slotW * 0.52).toFixed(1)}
                              y={optY.toFixed(1)}
                              width={barW.toFixed(1)}
                              height={Math.max(0, padT + plotH - optY).toFixed(1)}
                              fill="#10b981"
                              fillOpacity="0.92"
                              rx="1.5"
                            />
                            <text
                              x={chartGeom.xCenter(h).toFixed(1)}
                              y={svgH - 12}
                              textAnchor="middle"
                              fill={isMaint ? '#fda4af' : '#94a3b8'}
                              fontSize="9.5"
                            >
                              {String(h).padStart(2, '0')}
                            </text>
                          </g>
                        );
                      }

                      // Stacked production units bars
                      let cum = 0;
                      const barW = Math.max(6, slotW * 0.58);
                      const barX = slotX + (slotW - barW) / 2;
                      return (
                        <g key={`hour-u-${h}`}>
                          {isMaint && (
                            <rect
                              x={slotX.toFixed(1)}
                              y={padT}
                              width={slotW.toFixed(1)}
                              height={plotH}
                              fill="#991b1b"
                              fillOpacity="0.22"
                            />
                          )}
                          {result.schedules.map((sched, sIdx) => {
                            const u = sched.units[h] ?? 0;
                            const yBottom = chartGeom.yUnits(cum);
                            cum += u;
                            const yTop = chartGeom.yUnits(cum);
                            const barH = Math.max(0, yBottom - yTop);
                            if (barH <= 0.1) return null;
                            return (
                              <rect
                                key={`${sched.id}-${h}`}
                                x={barX.toFixed(1)}
                                y={yTop.toFixed(1)}
                                width={barW.toFixed(1)}
                                height={barH.toFixed(1)}
                                fill={SERIES_COLORS[sIdx % SERIES_COLORS.length]}
                                rx="1.5"
                              />
                            );
                          })}
                          <text
                            x={chartGeom.xCenter(h).toFixed(1)}
                            y={svgH - 12}
                            textAnchor="middle"
                            fill={isMaint ? '#fda4af' : '#94a3b8'}
                            fontSize="9.5"
                          >
                            {String(h).padStart(2, '0')}
                          </text>
                        </g>
                      );
                    })}

                    {/* Site limit dashed line (Power mode) */}
                    {chartMode === 'power' && (
                      <g>
                        <line
                          x1={padL}
                          y1={chartGeom.yKw(activeInputs.site_limit_kw).toFixed(1)}
                          x2={svgW - padR}
                          y2={chartGeom.yKw(activeInputs.site_limit_kw).toFixed(1)}
                          stroke="#fb7185"
                          strokeWidth="1.5"
                          strokeDasharray="5 4"
                        />
                        <text
                          x={padL + 6}
                          y={(chartGeom.yKw(activeInputs.site_limit_kw) - 4).toFixed(1)}
                          fill="#fda4af"
                          fontSize="10"
                        >
                          上限 {activeInputs.site_limit_kw} kW
                        </text>
                      </g>
                    )}

                    {/* Tariff line overlay */}
                    <polyline
                      fill="none"
                      stroke="#f59e0b"
                      strokeWidth="2.4"
                      points={chartGeom.pricePolyline}
                    />
                    {activeInputs.prices.map((p, h) => (
                      <circle
                        key={`price-pt-${h}`}
                        cx={chartGeom.xCenter(h).toFixed(1)}
                        cy={chartGeom.yPrice(p).toFixed(1)}
                        r="2.8"
                        fill="#fbbf24"
                        stroke="#0f172a"
                        strokeWidth="1"
                      />
                    ))}
                  </svg>
                </div>
              )}
            </>
          ) : (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-8 text-center text-xs text-slate-400">
              {loading || solving
                ? '正在运行设备级 MILP 求解器…'
                : '当前无可行排程结果，请调整左侧设备约束参数后重新求解。'}
            </div>
          )}
        </div>
      </section>

      {/* 24-hour Schedule Detail Table */}
      {result && activeInputs && metrics && (
        <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">24 小时逐时启停与产量排程明细</h3>
            <span className="text-xs text-emerald-300">
              {result.constraints_reconciled ? '约束核验通过 (constraints_reconciled)' : '约束待复核'}
            </span>
          </div>
          <div className="max-h-96 overflow-auto">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 border-b border-slate-800 bg-slate-900 text-slate-400">
                <tr>
                  <th className="py-2 pr-3">时刻</th>
                  <th className="py-2 pr-3 text-right">电价 (元/kWh)</th>
                  <th className="py-2 pr-3 text-right">基线负荷 (kW)</th>
                  <th className="py-2 pr-3 text-right">优化负荷 (kW)</th>
                  {activeInputs.equipment.map(spec => (
                    <th key={`th-base-${spec.id}`} className="py-2 pr-3">
                      {spec.id} 原方案
                    </th>
                  ))}
                  {activeInputs.equipment.map(spec => (
                    <th key={`th-opt-${spec.id}`} className="py-2 pr-3">
                      {spec.id} 优化排程
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {activeInputs.prices.map((price, h) => (
                  <tr key={`row-h-${h}`} className="hover:bg-slate-800/40">
                    <td className="py-1.5 pr-3 font-mono text-slate-300">
                      {String(h).padStart(2, '0')}:00
                    </td>
                    <td className="py-1.5 pr-3 text-right font-mono text-amber-300">
                      {price.toFixed(2)}
                    </td>
                    <td className="py-1.5 pr-3 text-right text-slate-400">
                      {metrics.baselineKw[h].toFixed(1)}
                    </td>
                    <td className="py-1.5 pr-3 text-right font-semibold text-emerald-300">
                      {metrics.optimizedKw[h].toFixed(1)}
                    </td>
                    {activeInputs.equipment.map(spec => {
                      const isMaint = (spec.maintenance_hours ?? []).includes(h);
                      const isOn = spec.baseline_on[h] === 1;
                      return (
                        <td key={`td-base-${spec.id}-${h}`} className="py-1.5 pr-3">
                          {isMaint ? (
                            <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[11px] text-rose-300">
                              检修
                            </span>
                          ) : isOn ? (
                            <span className="text-slate-300">开机 {spec.baseline_units[h].toFixed(1)}</span>
                          ) : (
                            <span className="text-slate-500">停机</span>
                          )}
                        </td>
                      );
                    })}
                    {activeInputs.equipment.map(spec => {
                      const sched = metrics.byId.get(spec.id);
                      const isMaint = (spec.maintenance_hours ?? []).includes(h);
                      const isOn = sched?.on[h] === 1;
                      const isStart = sched?.starts[h] === 1;
                      return (
                        <td key={`td-opt-${spec.id}-${h}`} className="py-1.5 pr-3">
                          {isMaint ? (
                            <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[11px] text-rose-300">
                              检修
                            </span>
                          ) : isOn ? (
                            <span className="inline-flex items-center gap-1 text-emerald-300">
                              <span>开机 {(sched?.units[h] ?? 0).toFixed(1)}</span>
                              {isStart && (
                                <span className="rounded bg-sky-500/20 px-1 py-0.5 text-[10px] text-sky-300">
                                  启
                                </span>
                              )}
                            </span>
                          ) : (
                            <span className="text-slate-500">停机</span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-3 border-t border-slate-800 pt-2.5 text-[11px] leading-relaxed text-slate-400">
            模型假设：{result.assumptions}
          </p>
        </section>
      )}
    </div>
  );
}

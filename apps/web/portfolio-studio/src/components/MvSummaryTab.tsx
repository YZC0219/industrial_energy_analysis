import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ApiError, studioApi } from '../api/client';
import type { MvSummaryResponse } from '../types/mv';

interface Props {
  onUnauthorized: () => void;
}

const SITE_TITLES: Record<string, string> = {
  industrial1: '德国工业站 1',
  industrial2: '德国工业站 2',
  industrial3: '德国工业站 3',
};

function fmtYuan(value: number): string {
  const sign = value < 0 ? '-' : '';
  return `${sign}¥${Math.abs(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function fmtVerifiedYuan(value: number | null | undefined): string {
  if (value == null) return '暂无核验数据';
  return fmtYuan(value);
}

function fmtVerifiedKwh(value: number | null | undefined): string {
  if (value == null) return '暂无核验数据';
  return `${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kWh`;
}

function fmtOptionalYuan(value: number | null | undefined, emptyLabel = '—'): string {
  if (value == null) return emptyLabel;
  return fmtYuan(value);
}

export function MvSummaryTab({ onUnauthorized }: Props) {
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [data, setData] = useState<MvSummaryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadSummary = useCallback(
    async (start: string, end: string) => {
      if (start && end && start > end) {
        setError('开始日期不能晚于结束日期（UTC）');
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const res = await studioApi.mvPortfolioSummary({
          start: start || undefined,
          end: end || undefined,
        });
        setData(res);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(err instanceof Error ? err.message : '加载跨厂 M&V 实测汇总失败');
      } finally {
        setLoading(false);
      }
    },
    [onUnauthorized],
  );

  useEffect(() => {
    void loadSummary('', '');
  }, [loadSummary]);

  function handleFilterSubmit(e: FormEvent) {
    e.preventDefault();
    void loadSummary(startDate, endDate);
  }

  function handleClearDates() {
    setStartDate('');
    setEndDate('');
    void loadSummary('', '');
  }

  const activeRangeLabel =
    data?.start_utc || data?.end_utc
      ? `${data.start_utc ?? '起始'} → ${data.end_utc ?? '至今'} UTC`
      : '全部实测日 (UTC)';

  return (
    <div className="space-y-5">
      {/* UTC Date Filter Bar */}
      <form
        onSubmit={handleFilterSubmit}
        className="flex flex-wrap items-end justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/70 p-4"
      >
        <div className="flex flex-wrap items-end gap-3">
          <label className="block text-xs text-slate-300">
            实测开始日期 (UTC)
            <input
              type="date"
              aria-label="实测开始日期 (UTC)"
              value={startDate}
              onChange={e => setStartDate(e.target.value)}
              className="mt-1 block rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
            />
          </label>
          <label className="block text-xs text-slate-300">
            实测结束日期 (UTC)
            <input
              type="date"
              aria-label="实测结束日期 (UTC)"
              value={endDate}
              onChange={e => setEndDate(e.target.value)}
              className="mt-1 block rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
            />
          </label>
          <button
            type="submit"
            disabled={loading}
            className="rounded-xl bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
          >
            {loading ? '查询中…' : '应用 UTC 筛选'}
          </button>
          <button
            type="button"
            onClick={handleClearDates}
            disabled={loading}
            className="rounded-xl border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800 disabled:opacity-50"
          >
            全部实测日
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded-full border border-slate-700 bg-slate-950 px-3 py-1 text-slate-300">
            统计窗口：{activeRangeLabel} · {data?.currency ?? 'CNY'}
          </span>
          <button
            type="button"
            onClick={() => void loadSummary(startDate, endDate)}
            disabled={loading}
            className="rounded-lg border border-slate-700 px-3 py-1 text-xs text-slate-300 hover:bg-slate-800 disabled:opacity-50"
          >
            刷新台账
          </button>
        </div>
      </form>

      {/* Strict 4-Bucket M&V Accounting Notice */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/50 px-4 py-3 text-[11px] leading-relaxed text-slate-400">
        <strong className="text-slate-200">M&amp;V 严格分账口径：</strong>
        「已核验现场实测」仅汇总可比且无异常的现场电表日，无核验记录时显示「暂无核验数据」（绝不记为 0）；
        「单日方案预计」反映未取消现场任务的单日计划预估，不受 UTC 实测日期筛选影响；
        「历史演练」与「未计入核验」均严格隔离，不计入实测收益。
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-sm text-rose-200"
        >
          {error}
        </div>
      )}

      {data && (
        <>
          {/* Global Totals Section */}
          <section aria-label="全集团 M&V 汇总" className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-white">全集团跨厂 M&amp;V 总览 (all)</h2>
              <span className="text-xs text-slate-400">
                现场任务 {data.totals.field_tasks} · 待核验 {data.totals.pending} · 演练 {data.totals.rehearsals} · 取消 {data.totals.cancelled}
              </span>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {/* 1. Confirmed Verified Field Actuals */}
              <div className="rounded-2xl border border-emerald-500/35 bg-slate-900/80 p-4">
                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-300">已核验现场实测收益</span>
                  <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] text-emerald-300">
                    confirmed
                  </span>
                </div>
                <div
                  className={`mt-2 text-lg font-bold ${
                    data.totals.confirmed.actual_saving_yuan == null
                      ? 'text-amber-300'
                      : data.totals.confirmed.actual_saving_yuan < 0
                        ? 'text-rose-300'
                        : 'text-emerald-300'
                  }`}
                >
                  {fmtVerifiedYuan(data.totals.confirmed.actual_saving_yuan)}
                </div>
                <div className="mt-1 text-[11px] text-slate-400">
                  {data.totals.confirmed.tasks} 项任务 · {data.totals.confirmed.meter_days} 个计量日
                </div>
                <div className="mt-0.5 text-[11px] text-slate-500">
                  少购电量：{fmtVerifiedKwh(data.totals.confirmed.actual_saved_kwh)}
                </div>
              </div>

              {/* 2. Single-day Plan Estimate (Not Actual) */}
              <div className="rounded-2xl border border-sky-500/30 bg-slate-900/80 p-4">
                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-300">单日方案预计（非实测）</span>
                  <span className="rounded-full bg-sky-500/15 px-2 py-0.5 text-[10px] text-sky-300">
                    expected
                  </span>
                </div>
                <div className="mt-2 text-lg font-bold text-sky-200">
                  {fmtOptionalYuan(data.totals.expected_saving_yuan, '暂无现场计划')}
                </div>
                <div className="mt-1 text-[11px] text-slate-400">
                  现场任务 {data.totals.field_tasks} 项 · 待核验 {data.totals.pending} 项
                </div>
                <div className="mt-0.5 text-[11px] text-slate-500">
                  预计少购：{data.totals.expected_saved_kwh == null ? '—' : `${data.totals.expected_saved_kwh.toFixed(2)} kWh`}
                </div>
              </div>

              {/* 3. Rehearsals (Not Credited) */}
              <div className="rounded-2xl border border-violet-500/30 bg-slate-900/80 p-4">
                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-300">历史演练（不计入实测）</span>
                  <span className="rounded-full bg-violet-500/15 px-2 py-0.5 text-[10px] text-violet-300">
                    rehearsals
                  </span>
                </div>
                <div className="mt-2 text-lg font-bold text-violet-200">
                  {data.totals.rehearsals} 项演练
                </div>
                <div className="mt-1 text-[11px] text-slate-400">
                  已取消任务 {data.totals.cancelled} 项
                </div>
                <div className="mt-0.5 text-[11px] text-slate-500">
                  演练回放与实测台账物理隔离
                </div>
              </div>

              {/* 4. Uncredited Reviews */}
              <div className="rounded-2xl border border-amber-500/30 bg-slate-900/80 p-4">
                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-300">未计入核验（仅记录）</span>
                  <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] text-amber-300">
                    uncredited
                  </span>
                </div>
                <div className="mt-2 text-lg font-bold text-amber-200">
                  {data.totals.uncredited} 项未计入
                </div>
                <div className="mt-1 text-[11px] text-slate-400">
                  多日校正：{fmtVerifiedYuan(data.totals.multi_day.actual_saving_yuan)}
                </div>
                <div className="mt-0.5 text-[11px] text-slate-500">
                  单日同价：{fmtVerifiedYuan(data.totals.single_day.actual_saving_yuan)}
                </div>
              </div>
            </div>

            {/* Multi-day M&V Effect Decomposition */}
            <div className="grid grid-cols-2 gap-2.5 rounded-2xl border border-slate-800 bg-slate-900/60 p-3 text-xs sm:grid-cols-4">
              <div className="rounded-xl bg-slate-950/70 p-2.5">
                <div className="text-[11px] text-slate-400">多日账单差额</div>
                <div className="mt-1 font-semibold text-slate-200">
                  {fmtOptionalYuan(data.totals.multi_day.bill_difference_yuan)}
                </div>
              </div>
              <div className="rounded-xl bg-slate-950/70 p-2.5">
                <div className="text-[11px] text-slate-400">电价波动影响</div>
                <div className="mt-1 font-semibold text-slate-200">
                  {fmtOptionalYuan(data.totals.multi_day.price_effect_yuan)}
                </div>
              </div>
              <div className="rounded-xl bg-slate-950/70 p-2.5">
                <div className="text-[11px] text-slate-400">生产负荷影响</div>
                <div className="mt-1 font-semibold text-slate-200">
                  {fmtOptionalYuan(data.totals.multi_day.production_effect_yuan)}
                </div>
              </div>
              <div className="rounded-xl bg-slate-950/70 p-2.5">
                <div className="text-[11px] text-slate-400">气温天气影响</div>
                <div className="mt-1 font-semibold text-slate-200">
                  {fmtOptionalYuan(data.totals.multi_day.weather_effect_yuan)}
                </div>
              </div>
            </div>
          </section>

          {/* Per-Site Cards (industrial1, industrial2, industrial3) */}
          <section aria-label="分厂 M&V 实测台账" className="space-y-3">
            <h2 className="text-sm font-semibold text-white">分厂实测与口径分离卡片</h2>
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              {data.items.map(item => (
                <article
                  key={item.site}
                  className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/75 p-4"
                >
                  <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
                    <div>
                      <h3 className="text-sm font-semibold text-white">
                        {SITE_TITLES[item.site] ?? item.site}
                      </h3>
                      <span className="font-mono text-[11px] text-emerald-300">{item.site}</span>
                    </div>
                    <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 text-[11px] text-slate-300">
                      {item.confirmed.meter_days} 计量日
                    </span>
                  </div>

                  {/* Verified Actuals */}
                  <div className="rounded-xl border border-emerald-500/25 bg-slate-950/80 p-3">
                    <div className="flex items-center justify-between text-[11px] text-slate-400">
                      <span>已核验现场实测收益</span>
                      <span>{item.confirmed.tasks} 项任务</span>
                    </div>
                    <div
                      className={`mt-1 text-base font-bold ${
                        item.confirmed.actual_saving_yuan == null
                          ? 'text-amber-300'
                          : item.confirmed.actual_saving_yuan < 0
                            ? 'text-rose-300'
                            : 'text-emerald-300'
                      }`}
                    >
                      {fmtVerifiedYuan(item.confirmed.actual_saving_yuan)}
                    </div>
                    <div className="mt-1 text-[11px] text-slate-500">
                      少购电量：{fmtVerifiedKwh(item.confirmed.actual_saved_kwh)}
                    </div>
                  </div>

                  {/* Strictly separated plan estimate, rehearsals, uncredited */}
                  <div className="space-y-1.5 text-xs">
                    <div className="flex items-center justify-between rounded-lg bg-slate-950/60 px-2.5 py-1.5">
                      <span className="text-slate-400">单日方案预计（非实测）</span>
                      <span className="font-semibold text-sky-300">
                        {fmtOptionalYuan(item.expected_saving_yuan, '暂无现场计划')}
                      </span>
                    </div>
                    <div className="flex items-center justify-between rounded-lg bg-slate-950/60 px-2.5 py-1.5">
                      <span className="text-slate-400">现场任务 / 待核验</span>
                      <span className="text-slate-200">
                        {item.field_tasks} 项 / {item.pending} 项
                      </span>
                    </div>
                    <div className="flex items-center justify-between rounded-lg bg-slate-950/60 px-2.5 py-1.5">
                      <span className="text-slate-400">历史演练（不计入实测）</span>
                      <span className="font-semibold text-violet-300">{item.rehearsals} 项</span>
                    </div>
                    <div className="flex items-center justify-between rounded-lg bg-slate-950/60 px-2.5 py-1.5">
                      <span className="text-slate-400">未计入核验 (uncredited)</span>
                      <span className="font-semibold text-amber-300">{item.uncredited} 项</span>
                    </div>
                  </div>

                  <div className="flex items-center justify-between border-t border-slate-800 pt-2 text-[11px] text-slate-500">
                    <span>多日：{fmtVerifiedYuan(item.multi_day.actual_saving_yuan)}</span>
                    <span>单日：{fmtVerifiedYuan(item.single_day.actual_saving_yuan)}</span>
                    <span>取消：{item.cancelled}</span>
                  </div>
                </article>
              ))}
            </div>
          </section>

          {/* Verified Meter-Day Detail Table */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">
                已核验现场电表日明细 · {data.days.length} 条
              </h3>
              <span className="text-xs text-slate-400">每块电表每个 UTC 日最多计入一次</span>
            </div>

            {data.days.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-2 pr-3">UTC 日期</th>
                      <th className="py-2 pr-3">工厂</th>
                      <th className="py-2 pr-3">窗口天数</th>
                      <th className="py-2 pr-3 text-right">核验实测收益</th>
                      <th className="py-2 pr-3 text-right">少购电量 (kWh)</th>
                      <th className="py-2 pr-3 text-right">账单差额</th>
                      <th className="py-2">任务编号</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {data.days.map(row => (
                      <tr key={`${row.site}-${row.date_utc}-${row.task_id}`}>
                        <td className="py-2 pr-3 font-mono text-slate-300">{row.date_utc}</td>
                        <td className="py-2 pr-3 font-mono text-emerald-300">{row.site}</td>
                        <td className="py-2 pr-3 text-slate-300">{row.window_days} 天</td>
                        <td
                          className={`py-2 pr-3 text-right font-semibold ${
                            row.actual_saving_yuan != null && row.actual_saving_yuan < 0
                              ? 'text-rose-300'
                              : 'text-emerald-300'
                          }`}
                        >
                          {fmtVerifiedYuan(row.actual_saving_yuan)}
                        </td>
                        <td className="py-2 pr-3 text-right text-slate-300">
                          {row.actual_saved_kwh == null ? '—' : row.actual_saved_kwh.toFixed(2)}
                        </td>
                        <td className="py-2 pr-3 text-right text-slate-400">
                          {fmtOptionalYuan(row.bill_difference_yuan)}
                        </td>
                        <td className="py-2 font-mono text-slate-400">{row.task_id.slice(0, 8)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="py-6 text-center text-xs text-slate-500">
                所选 UTC 日期范围内暂无已核验的现场电表日记录（演练任务与未核验记录均不计入此表）。
              </p>
            )}
          </section>
        </>
      )}
    </div>
  );
}

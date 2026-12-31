import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from 'react';
import { ApiError, studioApi } from '../api/client';
import type {
  DataIngestResponse,
  EnterprisePlantSummary,
  EnterpriseQualityReport,
  QualityGrade,
  QuarantineRow,
} from '../types/enterpriseData';

interface Props {
  onUnauthorized: () => void;
}

const GRADE_STYLES: Record<QualityGrade, string> = {
  A: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
  B: 'border-sky-500/40 bg-sky-500/15 text-sky-300',
  C: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
  D: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
};

function fmtTs(ts: string | null | undefined): string {
  if (!ts) return '—';
  return ts.replace('T', ' ').replace('Z', ' UTC');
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

export function EnterpriseDataTab({ onUnauthorized }: Props) {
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

  // Ingest form state
  const [plantIdInput, setPlantIdInput] = useState<string>('cn_plant_demo');
  const [plantNameInput, setPlantNameInput] = useState<string>('华东示范工厂');
  const [mode, setMode] = useState<'incremental' | 'backfill'>('incremental');
  const [dryRun, setDryRun] = useState<boolean>(false);
  const [csvText, setCsvText] = useState<string>('');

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
            onClick={() => void loadPlants(selectedPlantId)}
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
    </div>
  );
}

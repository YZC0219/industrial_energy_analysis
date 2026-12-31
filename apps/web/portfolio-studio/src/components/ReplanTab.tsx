import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import { ApiError, studioApi } from '../api/client';
import type { ProposalSummary } from '../types/portfolio';
import type {
  ReplanConditions,
  ReplanContextResponse,
  ReplanEvidence,
  ReplanFieldReferenceOption,
  ReplanHistoryEntry,
  ReplanItem,
  ReplanPreviewResponse,
  ReplanReference,
  ReplanStage,
  ReplanWindow,
} from '../types/replan';

interface Props {
  proposals: ProposalSummary[];
  initialProposalId?: string | null;
  onUnauthorized: () => void;
  onReplanApplied: () => Promise<void> | void;
}

interface BasisDraft {
  /** '' = approved estimate, 'manual' = reported, 'unavailable' = expired field ref, else field_task_id */
  mode: string;
  reportedNet: string;
  source: string;
}

const STAGE_LABELS: Record<ReplanStage, string> = {
  assigned: '待开工',
  in_progress: '在建',
  implemented: '已实施',
  reviewed: '已核验',
  cancelled: '已取消',
};

const STAGE_BADGE_STYLES: Record<ReplanStage, string> = {
  assigned: 'border-sky-500/40 bg-sky-500/15 text-sky-200',
  in_progress: 'border-amber-500/40 bg-amber-500/15 text-amber-200',
  implemented: 'border-indigo-500/40 bg-indigo-500/15 text-indigo-200',
  reviewed: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200',
  cancelled: 'border-slate-600 bg-slate-800/80 text-slate-400',
};

const REASON_LABELS: Record<string, string> = {
  late_start: '原定开工日已过',
  staff_shortage: '可用人员减少',
  low_return: '收益低于立项预期',
  nonpositive: '扣除成本和风险后收益不为正',
  payback: '超过回收期上限',
  window: '剩余工期不足',
  not_ready: '场地尚未就绪，暂不能执行即时项目',
  capacity: '无法凑齐施工人员',
  shared_capacity: '优先安排了组合收益更高的项目',
  resumed: '恢复排期',
  crew_shift: '错开施工人员占用时段',
  running_locked: '保留在建人员',
  closed: '不参与重排',
  running_capacity: '在建项目已超过可用人数，请核对人手',
  running_window: '在建项目会超过原审批工期，请先复核剩余天数',
  nothing_pending: '没有待开工的项目',
  unchanged: '当前安排仍然可行，无需重复保存',
};

function fmtYuan(value: number | null | undefined): string {
  if (value == null) return '—';
  const sign = value < 0 ? '-' : '';
  return `${sign}¥${Math.abs(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function fmtSignedYuan(value: number | null | undefined): string {
  if (value == null) return '—';
  const prefix = value > 0 ? '+' : '';
  return `${prefix}${fmtYuan(value)}`;
}

function fmtDaySpan(win: ReplanWindow | undefined | null): string {
  if (!win) return '—';
  if (win.deferred) return '暂缓';
  if (!win.start_day || !win.end_day) return '即时 (第 0 天)';
  if (win.start_day === win.end_day) return `第 ${win.start_day} 天`;
  return `第 ${win.start_day}–${win.end_day} 天`;
}

function fmtTimestamp(iso: string): string {
  return `${iso.slice(0, 16).replace('T', ' ')} UTC`;
}

function translateItemReason(code: string, item: ReplanItem, conditions: ReplanConditions): string {
  if (code === 'site_delay') {
    const ready = conditions.ready_days[item.site];
    return ready ? `工厂最早第 ${ready} 天开工` : '场地延期就绪';
  }
  if (code === 'late_start' && item.late_days) {
    return `已晚开工 ${item.late_days} 天`;
  }
  return REASON_LABELS[code] || code;
}

function buildInitialBasisMap(frame: ReplanContextResponse): Record<string, BasisDraft> {
  const map: Record<string, BasisDraft> = {};
  for (const item of frame.items) {
    if (item.stage !== 'assigned') continue;
    const ref = frame.conditions.references[item.id];
    const options = item.reference_options ?? [];
    if (!ref) {
      map[item.id] = { mode: '', reportedNet: '', source: '' };
    } else if ('field_task_id' in ref) {
      const stillValid = options.some(o => o.field_task_id === ref.field_task_id);
      map[item.id] = {
        mode: stillValid ? ref.field_task_id : 'unavailable',
        reportedNet: '',
        source: '',
      };
    } else {
      map[item.id] = {
        mode: 'manual',
        reportedNet: String(ref.reported_net_yuan),
        source: ref.source,
      };
    }
  }
  return map;
}

function referenceHint(
  mode: string,
  options: ReplanFieldReferenceOption[],
): { text: string; isError: boolean } {
  if (!mode) return { text: '采用原立项审批预计净收益。', isError: false };
  if (mode === 'unavailable') {
    return {
      text: '原核验记录已不符合引用条件，请显式重新选择收益依据（系统不会静默回退至立项预计）。',
      isError: true,
    };
  }
  if (mode === 'manual') {
    return {
      text: '填入扣除投入及执行成本后的同周期净额，仅用于试算且不超过立项预计。',
      isError: false,
    };
  }
  const found = options.find(o => o.field_task_id === mode);
  if (!found) return { text: '', isError: false };
  return {
    text: `${found.first_day} – ${found.last_day} · 已核验合计 ${fmtYuan(found.observed_total_yuan)}（共 ${found.observed_days} 天，日均 ${fmtYuan(found.average_day_yuan)}/天）`,
    isError: false,
  };
}

function EvidenceNote({ evidence }: { evidence: ReplanEvidence | null | undefined }) {
  if (!evidence) return null;
  if (evidence.kind === 'verified_field') {
    return (
      <div className="mt-1 text-[11px] text-sky-300/90">
        现场核验 #{evidence.field_task_id.slice(0, 8)} · {evidence.observed_days} 天 · 预计每次{' '}
        {fmtYuan(evidence.approved_per_run_yuan)} → 实测日均 {fmtYuan(evidence.average_day_yuan)} · 按{' '}
        {evidence.runs} 次估算 · 相对立项 {fmtSignedYuan(evidence.net_difference_yuan)}
        {evidence.payback_runs != null ? ` · 回收期 ${evidence.payback_runs} 次` : ''}
      </div>
    );
  }
  return (
    <div className="mt-1 text-[11px] text-amber-300/90">
      外部填报（{evidence.source}）· 相对立项 {fmtSignedYuan(evidence.net_difference_yuan)}
      {evidence.payback_runs != null ? ` · 回收期 ${evidence.payback_runs} 次` : ''}
    </div>
  );
}

function TimelineBar({
  windowData,
  horizon,
  variant,
}: {
  windowData: ReplanWindow | undefined | null;
  horizon: number;
  variant: 'before' | 'after' | 'fixed';
}) {
  if (!windowData) return <span className="text-[11px] text-slate-500">—</span>;
  if (windowData.deferred) {
    return (
      <div className="space-y-1">
        <div className="replan-track" title="暂缓">
          <div className="replan-bar replan-bar--deferred" />
        </div>
        <div className="flex items-center justify-between text-[10px]">
          <span className="rounded bg-amber-500/20 px-1.5 py-0.5 font-semibold text-amber-300">
            暂缓 (Deferred)
          </span>
          <span className="text-slate-400">
            {windowData.net_yuan != null ? fmtYuan(windowData.net_yuan) : '—'}
          </span>
        </div>
      </div>
    );
  }
  const safeHorizon = Math.max(1, horizon);
  const hasSpan = Boolean(windowData.start_day && windowData.end_day);
  const leftPct = hasSpan ? Math.max(0, ((windowData.start_day! - 1) / safeHorizon) * 100) : 0;
  const widthPct = hasSpan
    ? Math.min(100 - leftPct, ((windowData.end_day! - windowData.start_day! + 1) / safeHorizon) * 100)
    : 6;

  return (
    <div className="space-y-1">
      <div className="replan-track" title={fmtDaySpan(windowData)}>
        <div
          className={`replan-bar replan-bar--${variant}`}
          style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
        />
      </div>
      <div className="flex items-center justify-between text-[10px] text-slate-300">
        <span>{fmtDaySpan(windowData)}</span>
        <span className={variant === 'after' ? 'font-semibold text-emerald-300' : 'text-slate-400'}>
          {windowData.net_yuan != null ? fmtYuan(windowData.net_yuan) : '—'}
        </span>
      </div>
    </div>
  );
}

function ComparisonTable({
  items,
  conditions,
  horizon,
  hasAfter,
}: {
  items: ReplanItem[];
  conditions: ReplanConditions;
  horizon: number;
  hasAfter: boolean;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[700px] text-left text-xs">
        <thead className="border-b border-slate-800 text-[11px] text-slate-400">
          <tr>
            <th className="py-2 pr-3">项目 / 工厂</th>
            <th className="py-2 pr-3">状态 · 人力</th>
            <th className="w-48 py-2 pr-3">{hasAfter ? '调整前排期' : '当前排期'}</th>
            {hasAfter && <th className="w-48 py-2 pr-3">调整后排期</th>}
            <th className="py-2">调整依据与原因</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800/70">
          {items.map(item => {
            const isWaiting = item.stage === 'assigned';
            const afterDeferred = Boolean(hasAfter && isWaiting && item.after?.deferred);
            const reasonTexts = (item.reasons ?? []).map(code =>
              translateItemReason(code, item, conditions),
            );
            if (item.overrun_days && item.overrun_days > 0) {
              reasonTexts.push(`预计晚完工 ${item.overrun_days} 天`);
            }
            return (
              <tr key={item.id} className="align-top">
                <td className="py-2.5 pr-3">
                  <div className="font-semibold text-white">{item.title || item.id}</div>
                  <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                    {item.site} · 立项 {fmtDaySpan(item.approved)} · {fmtYuan(item.net_yuan)}
                  </div>
                </td>
                <td className="py-2.5 pr-3 whitespace-nowrap">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${STAGE_BADGE_STYLES[item.stage]}`}
                    >
                      {STAGE_LABELS[item.stage]}
                    </span>
                    {afterDeferred && (
                      <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-300">
                        暂缓
                      </span>
                    )}
                  </div>
                  <div className="mt-1 text-[11px] text-slate-400">
                    {item.staff} 人 · {item.lead_days} 天
                  </div>
                </td>
                <td className="py-2.5 pr-3">
                  {isWaiting ? (
                    <TimelineBar windowData={item.before} horizon={horizon} variant="before" />
                  ) : item.reservation ? (
                    <TimelineBar windowData={item.reservation} horizon={horizon} variant="fixed" />
                  ) : (
                    <span className="text-[11px] text-slate-500">
                      {fmtDaySpan(item.before)}（已锁定）
                    </span>
                  )}
                </td>
                {hasAfter && (
                  <td className="py-2.5 pr-3">
                    {isWaiting ? (
                      <TimelineBar windowData={item.after} horizon={horizon} variant="after" />
                    ) : item.reservation ? (
                      <TimelineBar windowData={item.reservation} horizon={horizon} variant="fixed" />
                    ) : (
                      <span className="text-[11px] text-slate-500">不参与重排</span>
                    )}
                  </td>
                )}
                <td className="py-2.5 text-[11px] text-slate-300">
                  {reasonTexts.length > 0 ? (
                    <div className="flex flex-wrap gap-1">
                      {reasonTexts.map((txt, idx) => (
                        <span
                          key={idx}
                          className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-300"
                        >
                          {txt}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span className="text-slate-500">按原排期推进</span>
                  )}
                  <EvidenceNote evidence={item.evidence} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function DeviationBanner({ plan }: { plan: ReplanPreviewResponse }) {
  const d = plan.deviations;
  const parts: string[] = [];
  if (d.peak_shortage > 0 && d.first_shortage_day != null) {
    parts.push(`第 ${d.first_shortage_day} 天起共 ${d.shortage_days} 天缺人，峰值缺口 ${d.peak_shortage} 人`);
  }
  if (d.late_count > 0) parts.push(`${d.late_count} 项已过原定开工日`);
  if (d.overrun_count > 0) parts.push(`${d.overrun_count} 项在建预计延期`);
  if (d.below_target_count > 0) parts.push(`${d.below_target_count} 项收益低于立项预期`);
  if (d.field_references > 0) parts.push(`已引用 ${d.field_references} 条现场核验`);
  if (!parts.length) return null;
  return (
    <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-200">
      偏差诊断：{parts.join(' · ')}
    </div>
  );
}

export function ReplanTab({
  proposals,
  initialProposalId,
  onUnauthorized,
  onReplanApplied,
}: Props) {
  const eligibleProposals = useMemo(
    () => proposals.filter(p => p.status === 'approved' || p.status === 'dispatched'),
    [proposals],
  );

  const [selectedId, setSelectedId] = useState<string>(() => {
    if (initialProposalId && eligibleProposals.some(p => p.id === initialProposalId)) {
      return initialProposalId;
    }
    return eligibleProposals[0]?.id ?? '';
  });

  useEffect(() => {
    if (initialProposalId && eligibleProposals.some(p => p.id === initialProposalId)) {
      setSelectedId(initialProposalId);
    } else if (!selectedId && eligibleProposals.length > 0) {
      setSelectedId(eligibleProposals[0].id);
    } else if (selectedId && !eligibleProposals.some(p => p.id === selectedId)) {
      setSelectedId(eligibleProposals[0]?.id ?? '');
    }
  }, [initialProposalId, eligibleProposals, selectedId]);

  const [context, setContext] = useState<ReplanContextResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);

  // Condition editor state
  const [asOfDay, setAsOfDay] = useState<number>(1);
  const [staffLimit, setStaffLimit] = useState<number>(1);
  const [restoreDay, setRestoreDay] = useState<string>('');
  const [readyDays, setReadyDays] = useState<Record<string, string>>({});
  const [remainingDays, setRemainingDays] = useState<Record<string, string>>({});
  const [basisMap, setBasisMap] = useState<Record<string, BasisDraft>>({});

  // Preview & apply state
  const [preview, setPreview] = useState<ReplanPreviewResponse | null>(null);
  const [previewConditionsJson, setPreviewConditionsJson] = useState<string | null>(null);
  const [applyActor, setApplyActor] = useState<string>('');
  const [applyNote, setApplyNote] = useState<string>('');

  const syncFormFromContext = useCallback((frame: ReplanContextResponse) => {
    setAsOfDay(frame.conditions.as_of_day);
    setStaffLimit(frame.conditions.staff_limit);
    setRestoreDay(frame.conditions.restore_day != null ? String(frame.conditions.restore_day) : '');

    const nextReady: Record<string, string> = {};
    for (const item of frame.items) {
      if (item.stage === 'assigned') {
        const val = frame.conditions.ready_days[item.site];
        nextReady[item.site] = val != null ? String(val) : '';
      }
    }
    setReadyDays(nextReady);

    const nextRemaining: Record<string, string> = {};
    for (const item of frame.items) {
      if (item.stage === 'in_progress') {
        const val = frame.conditions.remaining_days[item.id];
        nextRemaining[item.id] = val != null ? String(val) : String(Math.max(1, item.lead_days));
      }
    }
    setRemainingDays(nextRemaining);

    setBasisMap(buildInitialBasisMap(frame));
    setApplyActor(frame.subject || '能源经理');
    setApplyNote('');
    setPreview(null);
    setPreviewConditionsJson(null);
  }, []);

  const loadContext = useCallback(
    async (proposalId: string, savedRevision?: number) => {
      if (!proposalId) {
        setContext(null);
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const frame = await studioApi.replanContext(proposalId);
        setContext(frame);
        syncFormFromContext(frame);
        if (savedRevision != null) {
          setStatusNotice(`重排方案已保存为 v${savedRevision}，原审批快照与任务编号已完整保留。`);
        } else {
          setStatusNotice(null);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(err instanceof Error ? err.message : '加载重排上下文失败');
        setContext(null);
      } finally {
        setLoading(false);
      }
    },
    [onUnauthorized, syncFormFromContext],
  );

  useEffect(() => {
    if (selectedId) {
      void loadContext(selectedId);
    } else {
      setContext(null);
    }
  }, [selectedId, loadContext]);

  const waitingItems = useMemo(
    () => (context?.items ?? []).filter(i => i.stage === 'assigned'),
    [context],
  );
  const runningItems = useMemo(
    () => (context?.items ?? []).filter(i => i.stage === 'in_progress'),
    [context],
  );
  const pendingSites = useMemo(
    () => [...new Set(waitingItems.map(i => i.site))],
    [waitingItems],
  );

  const stageCounts = useMemo(() => {
    const counts: Record<ReplanStage, number> = {
      assigned: 0,
      in_progress: 0,
      implemented: 0,
      reviewed: 0,
      cancelled: 0,
    };
    for (const item of context?.items ?? []) {
      counts[item.stage] += 1;
    }
    return counts;
  }, [context]);

  const originalApprovedNet = useMemo(
    () => (context?.items ?? []).reduce((sum, item) => sum + (item.approved.net_yuan ?? item.net_yuan), 0),
    [context],
  );

  const currentEffectiveNet = useMemo(
    () =>
      (context?.items ?? []).reduce((sum, item) => {
        if (item.stage === 'cancelled' || item.before.deferred) return sum;
        return sum + (item.before.net_yuan ?? item.net_yuan);
      }, 0),
    [context],
  );

  const showRestoreDay = Boolean(
    context &&
      staffLimit < context.policy.staff_limit &&
      asOfDay < context.policy.max_lead_days,
  );

  const hasUnavailableBasis = useMemo(
    () => waitingItems.some(item => basisMap[item.id]?.mode === 'unavailable'),
    [waitingItems, basisMap],
  );

  function invalidatePreviewOnEdit() {
    if (preview) {
      setPreview(null);
      setPreviewConditionsJson(null);
      setStatusNotice('执行条件已修改，请重新点击「预览重排方案」后再确认应用。');
    }
  }

  function buildConditionsPayload(): { conditions: ReplanConditions | null; validationError: string | null } {
    if (!context) return { conditions: null, validationError: '尚未加载立项上下文' };

    const maxDay = Math.max(1, context.policy.max_lead_days);
    if (!Number.isInteger(asOfDay) || asOfDay < context.conditions.as_of_day || asOfDay > maxDay) {
      return {
        conditions: null,
        validationError: `当前第几天须为 ${context.conditions.as_of_day} 到 ${maxDay} 之间的整数`,
      };
    }
    if (!Number.isInteger(staffLimit) || staffLimit < 0 || staffLimit > context.policy.staff_limit) {
      return {
        conditions: null,
        validationError: `可用人数须为 0 到 ${context.policy.staff_limit} 之间的整数`,
      };
    }

    let parsedRestore: number | null = null;
    if (showRestoreDay && restoreDay.trim() !== '') {
      const val = Number(restoreDay);
      if (!Number.isInteger(val) || val <= asOfDay || val > context.policy.max_lead_days) {
        return {
          conditions: null,
          validationError: `恢复满员日须为 ${asOfDay + 1} 到 ${context.policy.max_lead_days} 之间的整数`,
        };
      }
      parsedRestore = val;
    }

    const readyOut: Record<string, number> = {};
    for (const site of pendingSites) {
      const raw = (readyDays[site] ?? '').trim();
      if (!raw) continue;
      const val = Number(raw);
      if (!Number.isInteger(val) || val < 1 || val > 3650) {
        return { conditions: null, validationError: `工厂 ${site} 的最早开工日须为 1–3650 的整数` };
      }
      readyOut[site] = val;
    }

    const remainingOut: Record<string, number> = {};
    for (const item of runningItems) {
      const raw = (remainingDays[item.id] ?? '').trim();
      const val = Number(raw);
      if (!raw || !Number.isInteger(val) || val < 1 || val > 3650) {
        return {
          conditions: null,
          validationError: `在建项目「${item.title || item.id}」的剩余天数须为 1–3650 的整数`,
        };
      }
      remainingOut[item.id] = val;
    }

    const referencesOut: Record<string, ReplanReference> = {};
    for (const item of waitingItems) {
      const draft = basisMap[item.id];
      if (!draft || draft.mode === '') continue;
      if (draft.mode === 'unavailable') {
        return {
          conditions: null,
          validationError: `项目「${item.title || item.id}」原引用的现场核验已失效，请显式重新选择收益依据后再预览。`,
        };
      }
      if (draft.mode === 'manual') {
        const net = Number(draft.reportedNet);
        const src = draft.source.trim();
        if (draft.reportedNet.trim() === '' || !Number.isFinite(net) || net < -1e9 || net > 1e9) {
          return {
            conditions: null,
            validationError: `项目「${item.title || item.id}」外部填报净收益格式无效`,
          };
        }
        if (!src) {
          return {
            conditions: null,
            validationError: `项目「${item.title || item.id}」外部填报必须填写数据来源`,
          };
        }
        referencesOut[item.id] = { reported_net_yuan: net, source: src };
      } else {
        referencesOut[item.id] = { field_task_id: draft.mode };
      }
    }

    return {
      conditions: {
        as_of_day: asOfDay,
        staff_limit: staffLimit,
        restore_day: parsedRestore,
        ready_days: readyOut,
        remaining_days: remainingOut,
        references: referencesOut,
      },
      validationError: null,
    };
  }

  async function handlePreviewSubmit(e: FormEvent) {
    e.preventDefault();
    if (!context) return;
    setError(null);
    setStatusNotice(null);

    const { conditions, validationError } = buildConditionsPayload();
    if (validationError || !conditions) {
      setError(validationError || '请检查输入条件');
      return;
    }

    setPreviewing(true);
    try {
      const res = await studioApi.previewReplan(context.proposal_id, {
        revision: context.revision,
        conditions,
      });
      setPreview(res);
      setPreviewConditionsJson(JSON.stringify(conditions));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : '预览重排方案失败');
    } finally {
      setPreviewing(false);
    }
  }

  async function handleApplySubmit(e: FormEvent) {
    e.preventDefault();
    if (!context || !preview || !preview.can_apply || !preview.preview_token) return;
    setError(null);

    const { conditions, validationError } = buildConditionsPayload();
    if (validationError || !conditions) {
      setError(validationError || '请检查输入条件');
      return;
    }
    if (JSON.stringify(conditions) !== previewConditionsJson) {
      setError('执行条件已发生变化，请重新预览后再应用。');
      setPreview(null);
      return;
    }
    if (!applyActor.trim() || !applyNote.trim()) {
      setError('请填写调整人和调整原因。');
      return;
    }

    setApplying(true);
    try {
      const saved = await studioApi.applyReplan(context.proposal_id, {
        revision: context.revision,
        conditions,
        preview_token: preview.preview_token,
        actor: applyActor.trim(),
        note: applyNote.trim(),
      });
      await Promise.all([
        loadContext(context.proposal_id, saved.revision),
        Promise.resolve(onReplanApplied()),
      ]);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : '应用重排失败（可能存在并发更新，请刷新进度）');
    } finally {
      setApplying(false);
    }
  }

  const horizon = Math.max(1, context?.policy.max_lead_days ?? 1);
  const canApplyNow = Boolean(
    context?.can_write &&
      preview &&
      preview.can_apply &&
      preview.preview_token &&
      !hasUnavailableBasis,
  );

  return (
    <div className="space-y-5">
      {/* Proposal Selector Bar */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-[260px] flex-1">
            <label className="block text-xs font-medium text-slate-300">
              选择已批准 / 已下发立项组合（共 {eligibleProposals.length} 项）
              <select
                value={selectedId}
                onChange={e => setSelectedId(e.target.value)}
                disabled={eligibleProposals.length === 0}
                className="mt-1.5 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-emerald-500 focus:outline-none"
              >
                {eligibleProposals.length === 0 ? (
                  <option value="">暂无已批准或已下发的投资组合立项</option>
                ) : (
                  eligibleProposals.map(p => (
                    <option key={p.id} value={p.id}>
                      {p.title} · {p.status === 'dispatched' ? '已下发' : '已批准'} · v{p.revision}
                      {p.replan_count ? `（已重排 ${p.replan_count} 次）` : ''} ·{' '}
                      {p.source === 'opsd' ? '德国三厂' : '自定义演练'}
                    </option>
                  ))
                )}
              </select>
            </label>
          </div>
          <div className="flex items-center gap-2">
            {context && (
              <span className="rounded-full border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-[11px] text-emerald-300">
                v{context.revision} · {context.portfolio_token.slice(0, 10)}
              </span>
            )}
            <button
              type="button"
              disabled={!selectedId || loading}
              onClick={() => void loadContext(selectedId)}
              className="rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
            >
              {loading ? '加载中…' : '刷新执行进度'}
            </button>
          </div>
        </div>
      </section>

      {eligibleProposals.length === 0 && (
        <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-8 text-center">
          <p className="text-sm font-medium text-slate-200">暂无可重排的立项组合</p>
          <p className="mt-1 text-xs text-slate-400">
            请先在「跨厂投资组合优化」页签提交立项并完成「批准」或「一键下发」，再返回此页进行执行偏差分析与动态重排。
          </p>
        </section>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {statusNotice && (
        <div
          role="status"
          className="rounded-xl border border-emerald-500/40 bg-emerald-950/50 px-4 py-3 text-xs text-emerald-200"
        >
          {statusNotice}
        </div>
      )}

      {context && (
        <>
          {/* Current Execution State Overview */}
          <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-xs text-slate-400">原审批净收益（立项基线）</div>
              <div className="mt-1 text-lg font-bold text-white">{fmtYuan(originalApprovedNet)}</div>
              <div className="mt-0.5 text-[11px] text-slate-500">
                预算上限 {fmtYuan(context.policy.budget_yuan)} · 工期 {context.policy.max_lead_days} 天
              </div>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-xs text-slate-400">当前有效净收益（估算）</div>
              <div className="mt-1 text-lg font-bold text-emerald-300">{fmtYuan(currentEffectiveNet)}</div>
              <div className="mt-0.5 text-[11px] text-slate-500">
                相对原审批 {fmtSignedYuan(currentEffectiveNet - originalApprovedNet)}
              </div>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-xs text-slate-400">审批人力与当前基线</div>
              <div className="mt-1 text-lg font-bold text-white">
                {context.conditions.staff_limit} / {context.policy.staff_limit} 人
              </div>
              <div className="mt-0.5 text-[11px] text-slate-500">
                基准日第 {context.conditions.as_of_day} 天 · 历史重排 {context.history.length} 次
              </div>
            </div>
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="text-xs text-slate-400">项目执行阶段分布（共 {context.items.length} 项）</div>
              <div className="mt-1.5 flex flex-wrap gap-1.5 text-[11px]">
                {(Object.keys(STAGE_LABELS) as ReplanStage[]).map(st => (
                  <span
                    key={st}
                    className={`rounded-full border px-2 py-0.5 ${STAGE_BADGE_STYLES[st]}`}
                  >
                    {STAGE_LABELS[st]} {stageCounts[st]}
                  </span>
                ))}
              </div>
            </div>
          </section>

          {/* Main Split: Condition Editor (left) + Schedule & Preview (right) */}
          <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* Condition Editor */}
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 lg:col-span-5">
              <h2 className="text-sm font-semibold text-white">执行条件与收益偏差修正</h2>
              <p className="mt-1 text-[11px] text-slate-400">
                仅重新排期「待开工」项目；在建项目保留占用人手，审批工期、预算与风险上限锁定不变。
              </p>

              {waitingItems.length === 0 ? (
                <div className="mt-4 rounded-xl border border-slate-800 bg-slate-950/70 p-4 text-xs text-slate-300">
                  {REASON_LABELS.nothing_pending}（所有项目均已开工、完工或取消，当前无需重排。）
                </div>
              ) : (
                <form onSubmit={handlePreviewSubmit} className="mt-4 space-y-4">
                  <div className="grid grid-cols-2 gap-3">
                    <label className="block text-xs text-slate-300">
                      当前第几天（as_of_day）
                      <input
                        type="number"
                        required
                        min={context.conditions.as_of_day}
                        max={horizon}
                        value={asOfDay}
                        onChange={e => {
                          setAsOfDay(Number(e.target.value));
                          invalidatePreviewOnEdit();
                        }}
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                      />
                    </label>
                    <label className="block text-xs text-slate-300">
                      当前可用人数（staff_limit）
                      <input
                        type="number"
                        required
                        min={0}
                        max={context.policy.staff_limit}
                        value={staffLimit}
                        onChange={e => {
                          setStaffLimit(Number(e.target.value));
                          invalidatePreviewOnEdit();
                        }}
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                      />
                    </label>
                  </div>

                  {showRestoreDay && (
                    <label className="block text-xs text-slate-300">
                      恢复满员日（可选，restore_day）
                      <input
                        type="number"
                        min={asOfDay + 1}
                        max={context.policy.max_lead_days}
                        value={restoreDay}
                        placeholder="留空则维持当前可用人数"
                        onChange={e => {
                          setRestoreDay(e.target.value);
                          invalidatePreviewOnEdit();
                        }}
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                      />
                    </label>
                  )}

                  {runningItems.length > 0 && (
                    <fieldset className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                      <legend className="px-1 text-xs font-semibold text-amber-200">
                        在建项目剩余天数（含今天）
                      </legend>
                      {runningItems.map(item => (
                        <label key={item.id} className="block text-xs text-slate-300">
                          {item.title || item.id}（{item.site} · {item.staff} 人）
                          <input
                            type="number"
                            required
                            min={1}
                            max={3650}
                            value={remainingDays[item.id] ?? ''}
                            onChange={e => {
                              const val = e.target.value;
                              setRemainingDays(prev => ({ ...prev, [item.id]: val }));
                              invalidatePreviewOnEdit();
                            }}
                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                          />
                        </label>
                      ))}
                    </fieldset>
                  )}

                  {pendingSites.length > 0 && (
                    <fieldset className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                      <legend className="px-1 text-xs font-semibold text-slate-200">
                        各厂最早开工日（ready_days，可选）
                      </legend>
                      <div className="grid grid-cols-2 gap-2.5">
                        {pendingSites.map(site => (
                          <label key={site} className="block text-xs text-slate-300">
                            <span className="font-mono">{site}</span>
                            <input
                              type="number"
                              min={1}
                              max={3650}
                              value={readyDays[site] ?? ''}
                              placeholder={`默认第 ${asOfDay} 天`}
                              onChange={e => {
                                const val = e.target.value;
                                setReadyDays(prev => ({ ...prev, [site]: val }));
                                invalidatePreviewOnEdit();
                              }}
                              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                            />
                          </label>
                        ))}
                      </div>
                    </fieldset>
                  )}

                  {/* Per-pending-item return basis / references */}
                  <fieldset className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                    <legend className="px-1 text-xs font-semibold text-slate-200">
                      待开工项目收益依据（核验引用 / 外部填报）
                    </legend>
                    <p className="text-[11px] text-slate-400">
                      仅同厂同方案的可比现场核验可引用；收益修正仅用于下行重估，不超过原立项净收益。
                    </p>
                    {waitingItems.map(item => {
                      const options = item.reference_options ?? [];
                      const draft = basisMap[item.id] ?? { mode: '', reportedNet: '', source: '' };
                      const lowOptions = options.filter(o => o.difference_per_run_yuan < 0);
                      const hint = referenceHint(draft.mode, options);

                      return (
                        <div
                          key={item.id}
                          className={`rounded-xl border p-2.5 ${
                            draft.mode === 'unavailable'
                              ? 'border-rose-500/60 bg-rose-950/30'
                              : 'border-slate-800 bg-slate-900/70'
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-1">
                            <span className="text-xs font-semibold text-white">
                              {item.title || item.id}
                            </span>
                            <span className="font-mono text-[10px] text-slate-400">{item.site}</span>
                          </div>

                          {lowOptions.length > 0 && (
                            <div className="mt-1 rounded border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-200">
                              注意：{lowOptions.length} 条同方案现场核验低于预期（立项预计每次{' '}
                              {fmtYuan(item.saving_yuan)}）
                            </div>
                          )}

                          <select
                            aria-label={`${item.title || item.id} 收益依据`}
                            value={draft.mode}
                            onChange={e => {
                              const nextMode = e.target.value;
                              setBasisMap(prev => ({
                                ...prev,
                                [item.id]: {
                                  ...(prev[item.id] ?? { reportedNet: '', source: '' }),
                                  mode: nextMode,
                                },
                              }));
                              invalidatePreviewOnEdit();
                            }}
                            className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                          >
                            {draft.mode === 'unavailable' && (
                              <option value="unavailable" disabled>
                                ⚠ 原核验记录已失效，请显式重选
                              </option>
                            )}
                            <option value="">按立项预计 · {fmtYuan(item.net_yuan)}</option>
                            {options.map(opt => (
                              <option key={opt.field_task_id} value={opt.field_task_id}>
                                现场核验 {opt.last_day} · {fmtYuan(opt.average_day_yuan)}/天 · #
                                {opt.field_task_id.slice(0, 6)}
                              </option>
                            ))}
                            <option value="manual">外部填报 · 仅试算</option>
                          </select>

                          {draft.mode === 'manual' && (
                            <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                              <label className="block text-[11px] text-slate-300">
                                同周期净收益（元）
                                <input
                                  type="number"
                                  step="0.01"
                                  min={-1000000000}
                                  max={1000000000}
                                  required
                                  value={draft.reportedNet}
                                  onChange={e => {
                                    const val = e.target.value;
                                    setBasisMap(prev => ({
                                      ...prev,
                                      [item.id]: { ...draft, reportedNet: val },
                                    }));
                                    invalidatePreviewOnEdit();
                                  }}
                                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-white"
                                />
                              </label>
                              <label className="block text-[11px] text-slate-300">
                                数据来源
                                <input
                                  type="text"
                                  required
                                  maxLength={1200}
                                  placeholder="如工厂复核单号"
                                  value={draft.source}
                                  onChange={e => {
                                    const val = e.target.value;
                                    setBasisMap(prev => ({
                                      ...prev,
                                      [item.id]: { ...draft, source: val },
                                    }));
                                    invalidatePreviewOnEdit();
                                  }}
                                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-white"
                                />
                              </label>
                            </div>
                          )}

                          <p
                            className={`mt-1.5 text-[11px] ${
                              hint.isError ? 'font-medium text-rose-300' : 'text-slate-400'
                            }`}
                          >
                            {hint.text}
                          </p>
                        </div>
                      );
                    })}
                  </fieldset>

                  <button
                    type="submit"
                    disabled={previewing || hasUnavailableBasis}
                    className="w-full rounded-xl bg-emerald-500 px-4 py-2.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {previewing ? '正在求解重排方案…' : '预览重排方案'}
                  </button>
                </form>
              )}
            </div>

            {/* Right Panel: Current Schedule or Preview Comparison + Apply Form */}
            <div className="space-y-4 lg:col-span-7">
              {preview ? (
                <div className="space-y-4 rounded-2xl border border-emerald-500/30 bg-slate-900/70 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-sm font-semibold text-white">重排前后对比预览</h2>
                    <span
                      className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                        preview.can_apply
                          ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                          : 'border-amber-500/40 bg-amber-500/15 text-amber-300'
                      }`}
                    >
                      {preview.can_apply ? '可应用重排' : '当前不可应用'}
                    </span>
                  </div>

                  {/* Summary Cards */}
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-[11px] text-slate-400">原审批净收益</div>
                      <div className="mt-1 text-sm font-bold text-slate-200">
                        {fmtYuan(originalApprovedNet)}
                      </div>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-[11px] text-slate-400">调整前待开工净收益</div>
                      <div className="mt-1 text-sm font-bold text-white">
                        {fmtYuan(preview.before.net_yuan)}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        排入 {preview.before.selected_count} 项
                      </div>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-[11px] text-slate-400">调整后预计净收益</div>
                      <div className="mt-1 text-sm font-bold text-emerald-300">
                        {fmtYuan(preview.after?.net_yuan ?? null)}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        {preview.after
                          ? `排入 ${preview.after.selected_count} · 暂缓 ${preview.remaining_count - preview.after.selected_count}`
                          : '无可行排期'}
                      </div>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-[11px] text-slate-400">净收益变化</div>
                      <div
                        className={`mt-1 text-sm font-bold ${
                          (preview.delta?.net_yuan ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'
                        }`}
                      >
                        {fmtSignedYuan(preview.delta?.net_yuan ?? null)}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        峰值 {preview.after?.peak_staff ?? preview.before.peak_staff} 人
                      </div>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-[11px] text-slate-400">可否应用 / 诊断</div>
                      <div className="mt-1 text-xs font-semibold text-white">
                        {preview.can_apply ? '校验通过' : '拦截'}
                      </div>
                      <div className="mt-0.5 text-[10px] text-slate-400">
                        {preview.reasons.length > 0
                          ? preview.reasons.map(r => REASON_LABELS[r] || r).join('；')
                          : '无冲突'}
                      </div>
                    </div>
                  </div>

                  <DeviationBanner plan={preview} />

                  {/* Comparison Table & Timeline */}
                  <ComparisonTable
                    items={preview.items}
                    conditions={preview.conditions}
                    horizon={horizon}
                    hasAfter={Boolean(preview.after)}
                  />

                  {/* Crew Intervals & Risk Audit */}
                  {preview.after && (
                    <details className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-xs text-slate-300">
                      <summary className="cursor-pointer font-medium text-slate-200">
                        核对分段用工与风险敞口（共 {preview.schedule.length} 个时段 · 完工日第{' '}
                        {preview.after.completion_days} 天）
                      </summary>
                      <div className="mt-2 space-y-1.5 text-[11px] text-slate-400">
                        <div>
                          风险调整后效用：{fmtYuan(preview.before.risk_adjusted_utility_yuan)} →{' '}
                          <span className="text-emerald-300">
                            {fmtYuan(preview.after.risk_adjusted_utility_yuan)}
                          </span>{' '}
                          · 风险时长：{preview.before.risk_hours}h → {preview.after.risk_hours}h ·
                          待投入：{fmtYuan(preview.before.upfront_yuan)} →{' '}
                          {fmtYuan(preview.after.upfront_yuan)}
                        </div>
                        {preview.schedule.map((seg, idx) => (
                          <div key={idx} className="font-mono text-slate-300">
                            第 {seg.start_day}–{seg.end_day} 天 · {seg.staff} 人 ·{' '}
                            {seg.project_ids.join(' / ')}
                          </div>
                        ))}
                      </div>
                    </details>
                  )}

                  {/* Estimate-only & M&V isolation notice */}
                  <div className="rounded-xl border border-sky-500/25 bg-sky-950/30 px-3.5 py-2.5 text-[11px] text-sky-200">
                    口径声明：重排结果均为决策估算（<code className="font-mono">is_estimate = true</code>
                    ），不计入现场实测台账；M&amp;V 实测核验独立追踪。系统不向现场设备发送控制指令。
                  </div>

                  {/* Apply Replan Form */}
                  {!context.can_write ? (
                    <p className="text-xs text-amber-300">
                      当前账号仅有只读权限，可预览重排方案，保存应用需要写入权限。
                    </p>
                  ) : (
                    <form
                      onSubmit={handleApplySubmit}
                      className="space-y-3 border-t border-slate-800 pt-4"
                    >
                      <div className="text-xs font-semibold text-white">确认应用重排方案</div>
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        <label className="block text-xs text-slate-300">
                          调整人（actor）
                          <input
                            type="text"
                            required
                            maxLength={64}
                            value={applyActor}
                            readOnly={Boolean(context.subject && context.subject !== 'local-dev')}
                            onChange={e => setApplyActor(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white read-only:opacity-75"
                          />
                        </label>
                        <label className="block text-xs text-slate-300">
                          调整原因（note）
                          <input
                            type="text"
                            required
                            maxLength={1200}
                            placeholder="如：一厂检修延期，施工人员先安排至三厂"
                            value={applyNote}
                            onChange={e => setApplyNote(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                          />
                        </label>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11px] text-slate-400">
                          预览指纹：
                          <span className="ml-1 font-mono text-emerald-300">
                            {preview.preview_token.slice(0, 12)}
                          </span>
                        </span>
                        <button
                          type="submit"
                          disabled={!canApplyNow || applying}
                          className="rounded-xl bg-emerald-500 px-5 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          {applying ? '正在保存重排…' : '确认应用重排'}
                        </button>
                      </div>
                    </form>
                  )}
                </div>
              ) : (
                <div className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                  <div className="flex items-center justify-between">
                    <h2 className="text-sm font-semibold text-white">当前有效执行排期</h2>
                    <span className="text-[11px] text-slate-400">
                      审批工期 1–{horizon} 天（相对立项起点）
                    </span>
                  </div>
                  <ComparisonTable
                    items={context.items}
                    conditions={context.conditions}
                    horizon={horizon}
                    hasAfter={false}
                  />
                  <p className="text-[11px] text-slate-400">
                    在左侧调整当前天数、可用人数、场地就绪日或引用现场核验后，点击「预览重排方案」查看调整前后对比。
                  </p>
                </div>
              )}

              {/* Replan Version History */}
              <div className="replan-history-card rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                <div className="mb-3 flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-white">
                    重排版本历史 · {context.history.length} 条记录
                  </h2>
                  <span className="text-[11px] text-slate-400">追加式不可篡改台账</span>
                </div>

                {context.history.length === 0 ? (
                  <p className="py-4 text-center text-xs text-slate-500">
                    暂无历史重排记录，当前仍沿用初始审批排期。
                  </p>
                ) : (
                  <div className="space-y-2.5">
                    {[...context.history].reverse().map((entry: ReplanHistoryEntry) => {
                      const beforeNet = entry.plan.before.net_yuan;
                      const afterNet = entry.plan.after?.net_yuan ?? null;
                      const deltaNet = entry.plan.delta?.net_yuan ?? null;
                      return (
                        <details
                          key={entry.revision}
                          className="rounded-xl border border-slate-800 bg-slate-950/70 p-3"
                        >
                          <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 text-xs">
                            <div className="flex items-center gap-2">
                              <span className="replan-chevron inline-block text-slate-400 transition-transform">
                                ▸
                              </span>
                              <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono font-semibold text-emerald-300">
                                v{entry.revision}
                              </span>
                              <span className="font-medium text-white">{entry.actor}</span>
                              <span className="text-slate-400">{fmtTimestamp(entry.recorded_at)}</span>
                            </div>
                            <div className="text-[11px] text-slate-300">
                              {fmtYuan(beforeNet)} →{' '}
                              <span className="font-semibold text-emerald-300">
                                {fmtYuan(afterNet)}
                              </span>{' '}
                              <span
                                className={
                                  (deltaNet ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                                }
                              >
                                ({fmtSignedYuan(deltaNet)})
                              </span>
                            </div>
                          </summary>
                          <div className="mt-3 space-y-3 border-t border-slate-800 pt-3">
                            <p className="text-xs text-slate-200">调整说明：{entry.note}</p>
                            <ComparisonTable
                              items={entry.plan.items}
                              conditions={entry.plan.conditions}
                              horizon={horizon}
                              hasAfter={Boolean(entry.plan.after)}
                            />
                          </div>
                        </details>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          </section>
        </>
      )}
    </div>
  );
}

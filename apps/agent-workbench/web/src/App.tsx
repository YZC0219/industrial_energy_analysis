import { useMemo, useState, type FormEvent } from 'react';
import { workbenchApi } from './api/client';
import { SettingsModal } from './components/SettingsModal';
import { useWorkbenchStream } from './hooks/useWorkbenchStream';
import type { JobItem, ProviderId } from './types/workbench';

interface StepDraft {
  roleId: string;
  provider: ProviderId;
  stage: number;
  lane: string;
}

const PRESETS: Record<string, { label: string; desc: string; steps: StepDraft[] }> = {
  parallel: {
    label: '并行多泳道开发',
    desc: 'S0 架构 → S1 并行三泳道(后/前/测) → S2 汇总审查',
    steps: [
      { roleId: 'architecture', provider: 'gemini', stage: 0, lane: 'arch' },
      { roleId: 'implementation', provider: 'deepseek', stage: 1, lane: 'backend' },
      { roleId: 'implementation', provider: 'deepseek', stage: 1, lane: 'frontend' },
      { roleId: 'testing', provider: 'deepseek', stage: 1, lane: 'tests' },
      { roleId: 'review', provider: 'codex', stage: 2, lane: 'final-review' },
    ],
  },
  experiment: {
    label: '架构 → 实验 → 审核',
    desc: 'Gemini 架构 · DeepSeek 实验实现 · Codex 独立审查',
    steps: [
      { roleId: 'architecture', provider: 'gemini', stage: 0, lane: 'arch' },
      { roleId: 'implementation', provider: 'deepseek', stage: 1, lane: 'impl' },
      { roleId: 'review', provider: 'codex', stage: 2, lane: 'review' },
    ],
  },
  audit: {
    label: '只读双模型会审',
    desc: 'Gemini 架构梳理 · Codex 安全与契约核验',
    steps: [
      { roleId: 'architecture', provider: 'gemini', stage: 0, lane: 'arch' },
      { roleId: 'review', provider: 'codex', stage: 1, lane: 'review' },
    ],
  },
};

const STATUS_BADGE: Record<string, string> = {
  queued: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  running: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  completed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  failed: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  cancelled: 'bg-slate-600/20 text-slate-300 border-slate-600/40',
  interrupted: 'bg-orange-500/15 text-orange-300 border-orange-500/30',
  pending: 'bg-slate-800 text-slate-400 border-slate-700',
};

const PROVIDER_BADGE: Record<ProviderId, string> = {
  gemini: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30',
  deepseek: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30',
  codex: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
};

export function App() {
  const { state, streamStatus, lastPingAt, streamError, manualReconnect } = useWorkbenchStream();
  const [selectedProjectId, setSelectedProjectId] = useState<string>('');
  const [activePreset, setActivePreset] = useState<string>('experiment');
  const [steps, setSteps] = useState<StepDraft[]>(PRESETS.experiment.steps);
  const [goal, setGoal] = useState('');
  const [allowWrite, setAllowWrite] = useState(false);
  const [useWorktree, setUseWorktree] = useState(true);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showAddProject, setShowAddProject] = useState(false);
  const [newProjName, setNewProjName] = useState('');
  const [newProjDir, setNewProjDir] = useState('');
  const [newProjDesc, setNewProjDesc] = useState('');
  const [actionError, setActionError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const effectiveProjectId = selectedProjectId || state?.projects[0]?.id || '';
  const selectedJob: JobItem | null = useMemo(() => {
    if (!state?.jobs.length) return null;
    if (selectedJobId) {
      const found = state.jobs.find(j => j.id === selectedJobId);
      if (found) return found;
    }
    return state.jobs[0];
  }, [state, selectedJobId]);

  const roleMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const r of state?.roles || []) map.set(r.id, r.name);
    return map;
  }, [state]);

  function applyPreset(key: string) {
    setActivePreset(key);
    setSteps(PRESETS[key].steps.map(s => ({ ...s })));
  }

  function updateStepProvider(index: number, provider: ProviderId) {
    setActivePreset('custom');
    setSteps(prev => prev.map((s, i) => (i === index ? { ...s, provider } : s)));
  }

  async function handleSubmitJob(e: FormEvent) {
    e.preventDefault();
    if (!effectiveProjectId || !goal.trim()) return;
    setSubmitting(true);
    setActionError(null);
    try {
      const created = await workbenchApi.createJob({
        projectId: effectiveProjectId,
        goal: goal.trim(),
        allowWrite,
        useWorktree: allowWrite && useWorktree,
        steps,
      });
      setSelectedJobId(created.id);
      setGoal('');
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '提交任务失败');
    } finally {
      setSubmitting(false);
    }
  }

  async function handleAddProject(e: FormEvent) {
    e.preventDefault();
    setActionError(null);
    try {
      const created = await workbenchApi.createProject({
        name: newProjName.trim(),
        directory: newProjDir.trim(),
        description: newProjDesc.trim(),
      });
      setSelectedProjectId(created.id);
      setNewProjName('');
      setNewProjDir('');
      setNewProjDesc('');
      setShowAddProject(false);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '添加项目失败');
    }
  }

  async function handleCancel(jobId: string) {
    setActionError(null);
    try {
      await workbenchApi.cancelJob(jobId);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '取消失败');
    }
  }

  async function handleCleanupWorktrees(jobId: string) {
    setActionError(null);
    try {
      await workbenchApi.cleanupWorktrees(jobId);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '清理 worktree 失败');
    }
  }

  function exportJobMarkdown(job: JobItem) {
    const blocks = [
      `# ${job.projectName} · 多模型协作任务 (${job.id.slice(0, 8)})`,
      `- 状态：${job.status}`,
      `- 目标：${job.goal}`,
      '',
      ...job.steps.flatMap((s, i) => [
        `## 第 ${i + 1} 步 · ${roleMap.get(s.roleId) || s.roleId} (${s.provider})`,
        s.result || '_暂无输出_',
        '',
      ]),
    ].join('\n');
    const url = URL.createObjectURL(new Blob([blocks], { type: 'text/markdown;charset=utf-8' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `workbench-job-${job.id.slice(0, 8)}.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-800/80 bg-slate-950/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-3">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500/15 font-mono text-sm font-bold text-emerald-400 ring-1 ring-emerald-500/30">
              ET
            </span>
            <div>
              <h1 className="text-base font-semibold text-white">EnergyTrace · 多模型 Agent 工作台</h1>
              <p className="text-xs text-slate-400">
                React 19 + TypeScript · SSE 实时事件流 · Gemini / DeepSeek / Codex 编排
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {state?.runtime && (
              <span className="rounded-full border border-sky-500/40 bg-sky-500/10 px-3 py-1 text-xs font-medium text-sky-300">
                并发槽位 {state.runtime.activeCount}/{state.runtime.maxConcurrency} · 排队 {state.runtime.queuedCount}
              </span>
            )}
            <button
              type="button"
              onClick={manualReconnect}
              title={lastPingAt ? `最近心跳：${lastPingAt}` : '点击重连 SSE'}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium ${
                streamStatus === 'connected'
                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                  : 'border-amber-500/40 bg-amber-500/10 text-amber-300'
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  streamStatus === 'connected' ? 'bg-emerald-400' : 'bg-amber-400 animate-pulse'
                }`}
              />
              {streamStatus === 'connected' ? 'SSE 实时流在线' : streamStatus === 'connecting' ? '正在连接 SSE…' : 'SSE 重连中…'}
            </button>
            <a
              href="/legacy"
              className="rounded-lg border border-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-900"
            >
              原版页面
            </a>
            <button
              type="button"
              onClick={() => setShowSettings(true)}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              连接与模型设置
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-5">
        {(streamError || actionError) && (
          <div
            role="alert"
            className="mb-4 rounded-xl border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-sm text-rose-200"
          >
            {actionError || streamError}
          </div>
        )}

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          {/* Left column: composer & history */}
          <section className="space-y-5 lg:col-span-5">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white">一键协作流预设</h2>
                <button
                  type="button"
                  onClick={() => setShowAddProject(v => !v)}
                  className="text-xs text-emerald-400 hover:text-emerald-300"
                >
                  {showAddProject ? '收起项目表单' : '+ 添加项目目录'}
                </button>
              </div>

              {showAddProject && (
                <form
                  onSubmit={handleAddProject}
                  className="mb-4 space-y-2 rounded-xl border border-slate-800 bg-slate-950/80 p-3"
                >
                  <input
                    value={newProjName}
                    onChange={e => setNewProjName(e.target.value)}
                    placeholder="项目名称"
                    required
                    className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                  />
                  <input
                    value={newProjDir}
                    onChange={e => setNewProjDir(e.target.value)}
                    placeholder="本机绝对路径（例如 D:\EnergyTrace-Phase2）"
                    required
                    className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 font-mono text-xs text-white"
                  />
                  <input
                    value={newProjDesc}
                    onChange={e => setNewProjDesc(e.target.value)}
                    placeholder="简短说明（可选）"
                    className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                  />
                  <button
                    type="submit"
                    className="w-full rounded-lg bg-emerald-500 py-1.5 text-xs font-medium text-slate-950 hover:bg-emerald-400"
                  >
                    注册项目
                  </button>
                </form>
              )}

              <div className="mb-4 grid grid-cols-1 gap-2 sm:grid-cols-3">
                {Object.entries(PRESETS).map(([key, item]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => applyPreset(key)}
                    className={`rounded-xl border p-2.5 text-left transition ${
                      activePreset === key
                        ? 'border-emerald-500/60 bg-emerald-500/10 text-white'
                        : 'border-slate-800 bg-slate-950/50 text-slate-300 hover:border-slate-700'
                    }`}
                  >
                    <div className="text-xs font-semibold">{item.label}</div>
                    <div className="mt-0.5 text-[11px] text-slate-400">{item.desc}</div>
                  </button>
                ))}
              </div>

              <form onSubmit={handleSubmitJob} className="space-y-3">
                <label className="block text-xs text-slate-300">
                  目标项目
                  <select
                    value={effectiveProjectId}
                    onChange={e => setSelectedProjectId(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                    required
                  >
                    {(state?.projects || []).map(p => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.directory})
                      </option>
                    ))}
                  </select>
                </label>

                <div className="space-y-1.5">
                  <div className="text-xs text-slate-400">执行阶段（同 Stage 并行）与模型分配</div>
                  {steps.map((step, idx) => (
                    <div
                      key={`${step.roleId}-${step.lane}-${idx}`}
                      className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-1.5"
                    >
                      <span className="text-xs text-slate-200">
                        <span className="mr-1.5 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                          S{step.stage}
                        </span>
                        {roleMap.get(step.roleId) || step.roleId}
                        <span className="ml-1.5 text-[11px] text-slate-400">({step.lane})</span>
                      </span>
                      <select
                        value={step.provider}
                        onChange={e => updateStepProvider(idx, e.target.value as ProviderId)}
                        className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                      >
                        <option value="gemini">Gemini</option>
                        <option value="deepseek">DeepSeek</option>
                        <option value="codex">Codex (GPT)</option>
                      </select>
                    </div>
                  ))}
                </div>

                <label className="block text-xs text-slate-300">
                  协作目标与验收要求
                  <textarea
                    rows={4}
                    value={goal}
                    onChange={e => setGoal(e.target.value)}
                    placeholder="描述架构范围、需要验证的指标或待审查文件…"
                    required
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-emerald-500 focus:outline-none"
                  />
                </label>

                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="space-y-1">
                    <label className="flex items-center gap-2 text-xs text-slate-300">
                      <input
                        type="checkbox"
                        checked={allowWrite}
                        onChange={e => setAllowWrite(e.target.checked)}
                        className="h-4 w-4 rounded border-slate-600 bg-slate-950 accent-emerald-500"
                      />
                      允许 Codex 写入工作区（默认只读，Review 恒只读）
                    </label>
                    {allowWrite && (
                      <label className="flex items-center gap-2 text-xs text-emerald-300">
                        <input
                          type="checkbox"
                          checked={useWorktree}
                          onChange={e => setUseWorktree(e.target.checked)}
                          className="h-4 w-4 rounded border-slate-600 bg-slate-950 accent-emerald-500"
                        />
                        启用 Git Worktree 隔离沙箱（多写泳道并行零冲突）
                      </label>
                    )}
                  </div>
                  <button
                    type="submit"
                    disabled={submitting || !effectiveProjectId}
                    className="rounded-xl bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                  >
                    {submitting ? '入队中…' : '启动多模型协作'}
                  </button>
                </div>
              </form>
            </div>

            {/* Job list */}
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white">
                  任务队列与历史 · {state?.jobs.length ?? 0}
                </h2>
                <span className="text-xs text-slate-400">
                  Codex 档位：{state?.settings.codexReasoningEffort || '默认'}
                </span>
              </div>
              <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
                {(state?.jobs || []).map(job => (
                  <button
                    key={job.id}
                    type="button"
                    onClick={() => setSelectedJobId(job.id)}
                    className={`w-full rounded-xl border p-3 text-left transition ${
                      selectedJob?.id === job.id
                        ? 'border-emerald-500/60 bg-slate-800/80'
                        : 'border-slate-800 bg-slate-950/60 hover:border-slate-700'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-xs font-medium text-white">{job.projectName}</span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[11px] ${
                          STATUS_BADGE[job.status] || STATUS_BADGE.pending
                        }`}
                      >
                        {job.status}
                      </span>
                    </div>
                    <p className="mt-1 line-clamp-2 text-xs text-slate-400">{job.goal}</p>
                    <div className="mt-2 flex flex-wrap gap-1">
                      {job.steps.map((s, idx) => (
                        <span
                          key={`${job.id}-${idx}`}
                          className={`rounded border px-1.5 py-0.5 text-[10px] ${PROVIDER_BADGE[s.provider]}`}
                        >
                          {s.provider}:{s.status}
                        </span>
                      ))}
                    </div>
                  </button>
                ))}
                {!state?.jobs.length && (
                  <p className="py-6 text-center text-xs text-slate-500">暂无协作任务，提交上方表单即可实时观察 SSE 流。</p>
                )}
              </div>
            </div>
          </section>

          {/* Right column: live job execution timeline & streaming logs */}
          <section className="space-y-5 lg:col-span-7">
            {selectedJob ? (
              <>
                <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <h2 className="text-base font-semibold text-white">{selectedJob.projectName}</h2>
                        <span
                          className={`rounded-full border px-2.5 py-0.5 text-xs ${
                            STATUS_BADGE[selectedJob.status] || STATUS_BADGE.pending
                          }`}
                        >
                          {selectedJob.status}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-slate-400">
                        ID: <span className="font-mono">{selectedJob.id.slice(0, 8)}</span> ·{' '}
                        {selectedJob.allowWrite ? '允许 Codex 写入' : '严格只读'} · v{selectedJob.revision ?? 1}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      {['queued', 'running'].includes(selectedJob.status) && (
                        <button
                          type="button"
                          onClick={() => handleCancel(selectedJob.id)}
                          className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/20"
                        >
                          取消任务
                        </button>
                      )}
                      {!['queued', 'running'].includes(selectedJob.status) &&
                        Boolean(selectedJob.worktrees?.some(w => w.status !== 'cleaned')) && (
                          <button
                            type="button"
                            onClick={() => handleCleanupWorktrees(selectedJob.id)}
                            className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-300 hover:bg-amber-500/20"
                          >
                            清理干净 Worktree
                          </button>
                        )}
                      <button
                        type="button"
                        onClick={() => exportJobMarkdown(selectedJob)}
                        className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
                      >
                        导出 Markdown ↓
                      </button>
                    </div>
                  </div>
                  <p className="mt-3 whitespace-pre-wrap rounded-xl bg-slate-950/70 p-3 text-xs leading-relaxed text-slate-300">
                    {selectedJob.goal}
                  </p>
                  {selectedJob.error && (
                    <div className="mt-3 rounded-xl border border-rose-500/40 bg-rose-950/50 p-3 text-xs text-rose-200">
                      {selectedJob.error}
                    </div>
                  )}
                </div>

                {/* Live SSE Log Console */}
                <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                  <div className="mb-2 flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-white">
                      SSE 实时日志流 · {selectedJob.logs.length} 条
                    </h3>
                    <span className="font-mono text-[11px] text-slate-400">
                      seq #{selectedJob.nextLogSeq ?? selectedJob.logs.length}
                    </span>
                  </div>
                  <div className="max-h-56 overflow-y-auto rounded-xl bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-300">
                    {selectedJob.logs.length ? (
                      selectedJob.logs.map(entry => (
                        <div key={entry.seq} className="border-b border-slate-900 py-1 last:border-0">
                          <span className="mr-2 text-slate-500">#{entry.seq}</span>
                          <span className="whitespace-pre-wrap break-all">{entry.text}</span>
                        </div>
                      ))
                    ) : (
                      <div className="text-slate-500">等待流式日志到达…</div>
                    )}
                  </div>
                </div>

                {/* Parallel Stage Swimlanes */}
                <div className="space-y-3">
                  {Array.from(
                    selectedJob.steps.reduce((acc, step, idx) => {
                      const s = step.stage ?? idx;
                      if (!acc.has(s)) acc.set(s, []);
                      acc.get(s)!.push({ step, idx });
                      return acc;
                    }, new Map<number, Array<{ step: JobItem['steps'][number]; idx: number }>>()),
                  )
                    .sort(([a], [b]) => a - b)
                    .map(([stageNum, group]) => (
                      <div key={`${selectedJob.id}-stage-${stageNum}`} className="space-y-2">
                        <div className="flex items-center justify-between text-xs text-slate-400">
                          <span>
                            Stage {stageNum} {group.length > 1 ? `· ${group.length} 泳道并行执行` : '· 单泳道'}
                          </span>
                        </div>
                        <div className={`grid grid-cols-1 gap-3 ${group.length > 1 ? 'md:grid-cols-2' : ''}`}>
                          {group.map(({ step, idx }) => (
                            <details
                              key={`${selectedJob.id}-step-${idx}`}
                              open={idx === selectedJob.steps.length - 1 || step.status === 'running'}
                              className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4"
                            >
                              <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 text-sm font-medium text-white">
                                <span className="flex flex-wrap items-center gap-1.5">
                                  <span className="text-slate-400">#{idx + 1}</span>
                                  <span>{roleMap.get(step.roleId) || step.roleId}</span>
                                  {step.lane && (
                                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                      {step.lane}
                                    </span>
                                  )}
                                  <span className={`rounded border px-2 py-0.5 text-xs ${PROVIDER_BADGE[step.provider]}`}>
                                    {step.provider}
                                  </span>
                                </span>
                                <span
                                  className={`rounded-full border px-2.5 py-0.5 text-xs ${
                                    STATUS_BADGE[step.status] || STATUS_BADGE.pending
                                  }`}
                                >
                                  {step.status} · {step.result.length} 字
                                </span>
                              </summary>
                              {step.branch && (
                                <div className="mt-2 rounded-lg bg-slate-950/80 px-2.5 py-1.5 font-mono text-[11px] text-emerald-300">
                                  分支：{step.branch}
                                </div>
                              )}
                              <pre className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-200">
                                {step.result || (step.status === 'running' ? '模型正在分析中…' : '暂无输出')}
                              </pre>
                            </details>
                          ))}
                        </div>
                      </div>
                    ))}
                </div>
              </>
            ) : (
              <div className="flex h-72 items-center justify-center rounded-2xl border border-dashed border-slate-800 text-sm text-slate-500">
                在左侧选择预设并启动任务，即可实时追踪多模型输出
              </div>
            )}
          </section>
        </div>
      </main>

      {showSettings && state && (
        <SettingsModal settings={state.settings} onClose={() => setShowSettings(false)} />
      )}
    </div>
  );
}

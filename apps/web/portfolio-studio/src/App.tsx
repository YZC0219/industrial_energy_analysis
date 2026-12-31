import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from 'react';
import { ApiError, clearMemoryToken, studioApi } from './api/client';
import { BudgetFrontier } from './components/BudgetFrontier';
import { EnterpriseDataTab } from './components/EnterpriseDataTab';
import { EquipmentScheduleTab } from './components/EquipmentScheduleTab';
import { LoginDialog } from './components/LoginDialog';
import { MvSummaryTab } from './components/MvSummaryTab';
import { ReplanTab } from './components/ReplanTab';
import { UncertaintyTab } from './components/UncertaintyTab';
import type { EnterprisePortfolioBridgeResponse } from './types/enterpriseData';
import type {
  AuthUser,
  CustomProject,
  DefaultsResponse,
  ExecutionStatus,
  PortfolioResult,
  ProposalsResponse,
} from './types/portfolio';
import type { UncertaintyItemInput } from './types/uncertainty';

type StudioTab = 'portfolio' | 'replan' | 'equipment' | 'mv' | 'uncertainty' | 'data';

const STUDIO_TABS: readonly { id: StudioTab; label: string; desc: string }[] = [
  { id: 'portfolio', label: '跨厂投资组合优化', desc: '0-1 MILP · 审批与原子下发' },
  { id: 'replan', label: '执行偏差与重排', desc: '动态重排 · 核验修正与版本历史' },
  { id: 'equipment', label: '设备级 MILP 排程', desc: '24 小时启停与电价避峰' },
  { id: 'mv', label: '跨厂 M&V 实测汇总', desc: '分厂核验与四口径隔离' },
  { id: 'uncertainty', label: '收益不确定性', desc: '电价波动 · 预测误差与压力测试' },
  { id: 'data', label: '企业数据与质量', desc: '增量接入 · 5维质量监控与隔离区' },
];

function fmtYuan(v: number | null | undefined): string {
  if (v == null) return '—';
  return `¥${v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

const STATUS_ZH: Record<string, string> = {
  proposed: '待审批',
  approved: '已批准',
  dispatched: '已下发',
  rejected: '已退回',
  withdrawn: '已撤回',
};

export function App() {
  const [activeTab, setActiveTab] = useState<StudioTab>('portfolio');
  const [replanProposalId, setReplanProposalId] = useState<string | null>(null);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [needsLogin, setNeedsLogin] = useState(false);
  const [defaults, setDefaults] = useState<DefaultsResponse | null>(null);
  const [source, setSource] = useState<'opsd' | 'custom'>('opsd');
  const [budget, setBudget] = useState<number>(15);
  const [staffLimit, setStaffLimit] = useState<number>(2);
  const [maxLeadDays, setMaxLeadDays] = useState<number>(14);
  const [maxRiskHours, setMaxRiskHours] = useState<number>(24);
  const [customProjects, setCustomProjects] = useState<CustomProject[]>([]);
  const [customPolicy, setCustomPolicy] = useState<Record<string, unknown> | null>(null);
  const [externalUncertainty, setExternalUncertainty] = useState<{
    label: string;
    items: UncertaintyItemInput[];
  } | null>(null);
  const [enterpriseBanner, setEnterpriseBanner] = useState<string | null>(null);
  const [lastRequest, setLastRequest] = useState<Record<string, unknown> | null>(null);
  const [result, setResult] = useState<PortfolioResult | null>(null);
  const [proposals, setProposals] = useState<ProposalsResponse | null>(null);
  const [execMap, setExecMap] = useState<Record<string, ExecutionStatus>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [propTitle, setPropTitle] = useState('跨厂节能投资组合立项');
  const [propActor, setPropActor] = useState('能源经理');
  const [propRationale, setPropRationale] = useState('基于 0-1 MILP 全局最优组合提交立项审批');
  const [reviewActor, setReviewActor] = useState('分管副总');
  const [reviewNote, setReviewNote] = useState('核验指纹与预算约束无误');
  const [dispatchOwner, setDispatchOwner] = useState('跨厂节能班组');
  const [dispatchWindow, setDispatchWindow] = useState<1 | 7 | 14 | 28>(7);

  const loadProposalsAndExec = useCallback(async () => {
    const pState = await studioApi.listProposals();
    setProposals(pState);
    const dispatched = pState.items.filter(i => i.status === 'dispatched');
    if (dispatched.length) {
      const entries = await Promise.all(
        dispatched.map(async item => {
          try {
            return [item.id, await studioApi.executionStatus(item.id)] as const;
          } catch {
            return null;
          }
        }),
      );
      const next: Record<string, ExecutionStatus> = {};
      for (const pair of entries) if (pair) next[pair[0]] = pair[1];
      setExecMap(next);
    } else {
      setExecMap({});
    }
  }, []);

  const runOptimize = useCallback(
    async (payload: Record<string, unknown>) => {
      setLoading(true);
      setError(null);
      try {
        const res = await studioApi.optimize(payload);
        setResult(res);
        setLastRequest(payload);
        setBudget(res.policy.budget_yuan);
        setStaffLimit(res.policy.staff_limit);
        setMaxLeadDays(res.policy.max_lead_days);
        setMaxRiskHours(res.policy.max_risk_hours);
        await loadProposalsAndExec();
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setNeedsLogin(true);
        } else {
          setError(err instanceof Error ? err.message : '求解失败');
        }
      } finally {
        setLoading(false);
      }
    },
    [loadProposalsAndExec],
  );

  const bootstrap = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const me = await studioApi.me();
      setUser(me);
      setNeedsLogin(false);
      if (me.subject && me.subject !== 'local-dev') {
        setPropActor(me.subject);
        setReviewActor(me.subject);
      }
      const defs = await studioApi.defaults();
      setDefaults(defs);
      setCustomProjects(defs.enterprise_demo.projects);
      await runOptimize({ ...defs.opsd_policy, source: 'opsd' });
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setNeedsLogin(true);
      } else {
        setError(err instanceof Error ? err.message : '初始化失败');
      }
      setLoading(false);
    }
  }, [runOptimize]);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  function switchSource(nextSource: 'opsd' | 'custom') {
    if (!defaults) return;
    setSource(nextSource);
    if (nextSource === 'opsd') {
      setEnterpriseBanner(null);
      void runOptimize({ ...defaults.opsd_policy, source: 'opsd' });
    } else {
      const projs = customProjects.length ? customProjects : defaults.enterprise_demo.projects;
      const basePolicy = customPolicy ?? defaults.enterprise_demo.policy;
      void runOptimize({ source: 'custom', ...basePolicy, projects: projs });
    }
  }

  function handleImportEnterprisePortfolio(bridge: EnterprisePortfolioBridgeResponse) {
    setSource('custom');
    setCustomProjects(bridge.projects);
    setCustomPolicy(bridge.policy);
    setEnterpriseBanner(
      `已从企业遥测闭环导入「${bridge.plant_name} (${bridge.plant_id})」共 ${bridge.projects.length} 项候选方案（${bridge.region} · ${bridge.factor_kg_per_kwh.toFixed(4)} kg/kWh · 碳价 ¥${bridge.carbon_price_yuan_per_tco2}/tCO2 · 潜在位置法减排 ${bridge.total_potential_location_tco2_per_year.toFixed(2)} tCO2/年）。`,
    );
    setActiveTab('portfolio');
    void runOptimize({
      source: 'custom',
      ...bridge.policy,
      projects: bridge.projects,
    });
  }

  function handleSendEnterpriseUncertainty(bridge: EnterprisePortfolioBridgeResponse) {
    setExternalUncertainty({
      label: `${bridge.plant_name} (${bridge.plant_id})`,
      items: bridge.uncertainty_items,
    });
    setActiveTab('uncertainty');
  }

  function handleOptimizeSubmit(e: FormEvent, overrideBudget?: number) {
    e.preventDefault();
    if (!defaults) return;
    const targetBudget = overrideBudget ?? budget;
    if (source === 'opsd') {
      void runOptimize({
        ...defaults.opsd_policy,
        source: 'opsd',
        budget_yuan: targetBudget,
        staff_limit: staffLimit,
        max_lead_days: maxLeadDays,
        max_review_hours: maxRiskHours,
      });
    } else {
      void runOptimize({
        ...(customPolicy ?? defaults.enterprise_demo.policy),
        source: 'custom',
        budget_yuan: targetBudget,
        staff_limit: staffLimit,
        max_lead_days: maxLeadDays,
        max_risk_hours: maxRiskHours,
        projects: customProjects,
      });
    }
  }

  async function handleCsvUpload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || !defaults) return;
    setError(null);
    try {
      const csv = await file.text();
      const res = await studioApi.importCsv({
        csv,
        budget_yuan: budget,
        staff_limit: staffLimit,
        max_lead_days: maxLeadDays,
        max_risk_hours: maxRiskHours,
        max_total_risk_hours: 45,
        max_projects: 5,
        max_payback_runs: 18,
      });
      setSource('custom');
      setCustomPolicy(null);
      setEnterpriseBanner(null);
      if (res.projects) setCustomProjects(res.projects);
      setResult(res);
      setLastRequest({
        source: 'custom',
        budget_yuan: res.policy.budget_yuan,
        staff_limit: res.policy.staff_limit,
        max_lead_days: res.policy.max_lead_days,
        max_risk_hours: res.policy.max_risk_hours,
        max_total_risk_hours: res.policy.max_total_risk_hours,
        max_projects: res.policy.max_projects,
        max_payback_runs: res.policy.max_payback_runs,
        projects: res.projects || customProjects,
      });
      await loadProposalsAndExec();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'CSV 导入失败');
    }
  }

  async function handleSubmitProposal(e: FormEvent) {
    e.preventDefault();
    if (!result || !lastRequest) return;
    setError(null);
    try {
      await studioApi.createProposal({
        title: propTitle.trim(),
        actor: propActor.trim(),
        rationale: propRationale.trim(),
        request: lastRequest,
        portfolio_token: result.portfolio_token,
      });
      await loadProposalsAndExec();
    } catch (err) {
      setError(err instanceof Error ? err.message : '提交立项失败');
    }
  }

  async function handleTransition(proposalId: string, revision: number, operation: 'approve' | 'reject' | 'withdraw') {
    setError(null);
    try {
      await studioApi.proposalEvent(proposalId, {
        operation,
        revision,
        actor: reviewActor.trim(),
        note: reviewNote.trim(),
      });
      await loadProposalsAndExec();
    } catch (err) {
      setError(err instanceof Error ? err.message : '审批操作失败');
      await loadProposalsAndExec();
    }
  }

  async function handleDispatch(proposalId: string, revision: number) {
    setError(null);
    try {
      await studioApi.dispatchProposal(proposalId, {
        revision,
        actor: reviewActor.trim(),
        owner: dispatchOwner.trim(),
        kind: 'replay',
        window_days: dispatchWindow,
        note: '从 React Studio 按批准快照一键下发历史对比演练任务',
      });
      await loadProposalsAndExec();
    } catch (err) {
      setError(err instanceof Error ? err.message : '下发失败');
      await loadProposalsAndExec();
    }
  }

  async function handleLogout() {
    await studioApi.logout();
    clearMemoryToken();
    setActiveTab('portfolio');
    setUser(null);
    setResult(null);
    setProposals(null);
    setExecMap({});
    setExternalUncertainty(null);
    setEnterpriseBanner(null);
    setCustomPolicy(null);
    setNeedsLogin(true);
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-800 bg-slate-950/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div>
            <h1 className="text-base font-semibold text-white">能迹 EnergyTrace · 跨厂投资组合决策看板</h1>
            <p className="text-xs text-slate-400">
              React 19 + TypeScript (Strict) · 0-1 MILP 全局最优 · SHA-256 防篡改审批与原子下发 · 设备只读
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <a href="/decisions" className="rounded-lg border border-slate-800 px-3 py-1.5 text-slate-300 hover:bg-slate-900">
              传统决策工作台
            </a>
            {user && (
              <span className="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-3 py-1 text-emerald-300">
                {user.subject} · {user.role} ({user.auth_mode})
              </span>
            )}
            {user?.auth_mode === 'jwt' && (
              <button
                type="button"
                onClick={handleLogout}
                className="rounded-lg border border-slate-700 px-3 py-1.5 text-slate-300 hover:bg-slate-800"
              >
                退出登录
              </button>
            )}
          </div>
        </div>
        <nav
          aria-label="工作台视图切换"
          className="mx-auto max-w-7xl border-t border-slate-800/80 px-4 py-2"
        >
          <div role="tablist" className="flex flex-wrap gap-2">
            {STUDIO_TABS.map(tab => {
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setActiveTab(tab.id)}
                  className={`flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs transition ${
                    selected
                      ? 'border-emerald-500 bg-emerald-500/15 font-semibold text-emerald-200'
                      : 'border-slate-800 bg-slate-900/60 text-slate-300 hover:border-slate-700 hover:bg-slate-900'
                  }`}
                >
                  <span>{tab.label}</span>
                  <span className="hidden text-[10px] font-normal text-slate-400 sm:inline">
                    {tab.desc}
                  </span>
                </button>
              );
            })}
          </div>
        </nav>
      </header>

      <main className="mx-auto max-w-7xl space-y-5 px-4 py-5">
        {activeTab === 'portfolio' && (
          <>
            {enterpriseBanner && (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/40 bg-emerald-950/50 px-4 py-2.5 text-xs text-emerald-200"
              >
                <span>{enterpriseBanner}</span>
                <button
                  type="button"
                  onClick={() => setEnterpriseBanner(null)}
                  className="rounded-lg border border-emerald-500/40 px-2.5 py-0.5 text-[11px] text-emerald-200 hover:bg-emerald-500/20"
                >
                  关闭提示
                </button>
              </div>
            )}

            {error && (
              <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-sm text-rose-200">
                {error}
              </div>
            )}

        {/* Controls & KPIs */}
        <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 lg:col-span-5">
            <div className="mb-3 flex gap-2">
              <button
                type="button"
                onClick={() => switchSource('opsd')}
                className={`flex-1 rounded-xl border py-2 text-xs font-semibold ${
                  source === 'opsd'
                    ? 'border-emerald-500 bg-emerald-500/15 text-emerald-200'
                    : 'border-slate-800 bg-slate-950 text-slate-400'
                }`}
              >
                德国三厂冻结预测 (OPSD)
              </button>
              <button
                type="button"
                onClick={() => switchSource('custom')}
                className={`flex-1 rounded-xl border py-2 text-xs font-semibold ${
                  source === 'custom'
                    ? 'border-emerald-500 bg-emerald-500/15 text-emerald-200'
                    : 'border-slate-800 bg-slate-950 text-slate-400'
                }`}
              >
                10 万元多厂预算演练
              </button>
            </div>

            <form onSubmit={handleOptimizeSubmit} className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <label className="block text-xs text-slate-300">
                  总投资预算（元）
                  <input
                    type="number"
                    step="0.01"
                    min={0}
                    value={budget}
                    onChange={e => setBudget(Number(e.target.value))}
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
                  />
                </label>
                <label className="block text-xs text-slate-300">
                  可用人员（人）
                  <input
                    type="number"
                    min={0}
                    value={staffLimit}
                    onChange={e => setStaffLimit(Number(e.target.value))}
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
                  />
                </label>
                <label className="block text-xs text-slate-300">
                  最长实施周期（天）
                  <input
                    type="number"
                    min={0}
                    value={maxLeadDays}
                    onChange={e => setMaxLeadDays(Number(e.target.value))}
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
                  />
                </label>
                <label className="block text-xs text-slate-300">
                  单方案风险上限（小时）
                  <input
                    type="number"
                    min={0}
                    value={maxRiskHours}
                    onChange={e => setMaxRiskHours(Number(e.target.value))}
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
                  />
                </label>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <label className="cursor-pointer rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800">
                  批量导入 CSV
                  <input type="file" accept=".csv,text/csv" onChange={handleCsvUpload} className="hidden" />
                </label>
                <button
                  type="submit"
                  disabled={loading}
                  className="rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                >
                  {loading ? '求解中…' : '求解精确 0-1 MILP 最优解'}
                </button>
              </div>
            </form>

            {result && (
              <p className="mt-3 rounded-xl bg-slate-950/70 p-2.5 text-[11px] leading-relaxed text-slate-400">
                仅用于投资决策试算（不控制现场设备；预计收益不计入实测台账）。快照指纹：
                <span className="ml-1 font-mono text-emerald-300">{result.portfolio_token.slice(0, 12)}</span>
              </p>
            )}
          </div>

          <div className="space-y-4 lg:col-span-7">
            {result && (
              <>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3">
                    <div className="text-xs text-slate-400">预计组合净收益（非实测）</div>
                    <div className="mt-1 text-lg font-bold text-emerald-300">{fmtYuan(result.summary.total_net_yuan)}</div>
                    <div className="text-[11px] text-slate-500">入选 {result.summary.selected_count} / {result.summary.eligible_count}</div>
                  </div>
                  <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3">
                    <div className="text-xs text-slate-400">预算占用</div>
                    <div className="mt-1 text-lg font-bold text-white">{fmtYuan(result.summary.total_upfront_yuan)}</div>
                    <div className="text-[11px] text-slate-500">{result.summary.budget_utilization_pct}% · 余 {fmtYuan(result.summary.remaining_budget_yuan)}</div>
                  </div>
                  <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3">
                    <div className="text-xs text-slate-400">人员占用</div>
                    <div className="mt-1 text-lg font-bold text-white">{result.summary.total_staff} / {result.policy.staff_limit}</div>
                    <div className="text-[11px] text-slate-500">最长周期 {result.summary.max_lead_days} 天</div>
                  </div>
                  <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-3">
                    <div className="text-xs text-slate-400">组合复核风险</div>
                    <div className="mt-1 text-lg font-bold text-white">{result.summary.total_risk_hours} h</div>
                    <div className="text-[11px] text-slate-500">瓶颈：{result.summary.binding_constraints.join(', ') || '无'}</div>
                  </div>
                </div>

                <BudgetFrontier
                  frontier={result.frontier}
                  onSelectBudget={nextBudget => {
                    setBudget(nextBudget);
                    handleOptimizeSubmit({ preventDefault() {} } as FormEvent, nextBudget);
                  }}
                />
              </>
            )}
          </div>
        </section>

        {/* Selected items & approval ledger */}
        {result && (
          <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 lg:col-span-6">
              <h2 className="mb-3 text-sm font-semibold text-white">推荐入选方案组合（{result.selected.length} 项）</h2>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-2 pr-3">工厂</th>
                      <th className="py-2 pr-3">方案</th>
                      <th className="py-2 pr-3 text-right">投入</th>
                      <th className="py-2 pr-3 text-right">预计净收益</th>
                      <th className="py-2 text-right">风险</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {result.selected.map(item => (
                      <tr key={item.id}>
                        <td className="py-2 pr-3 font-mono text-slate-300">{item.site}</td>
                        <td className="py-2 pr-3 text-white">{item.title || item.id}</td>
                        <td className="py-2 pr-3 text-right">{fmtYuan(item.upfront_yuan)}</td>
                        <td className="py-2 pr-3 text-right font-semibold text-emerald-300">{fmtYuan(item.net_yuan)}</td>
                        <td className="py-2 text-right text-slate-400">{item.risk_hours ?? 0}h</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {proposals?.can_write && result.summary.selected_count > 0 && (
                <form onSubmit={handleSubmitProposal} className="mt-4 space-y-2 border-t border-slate-800 pt-4">
                  <div className="text-xs font-semibold text-white">提交当前最优组合立项审批</div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <input
                      value={propTitle}
                      onChange={e => setPropTitle(e.target.value)}
                      required
                      placeholder="立项标题"
                      className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                    />
                    <input
                      value={propActor}
                      onChange={e => setPropActor(e.target.value)}
                      required
                      placeholder="提交人"
                      className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                    />
                  </div>
                  <input
                    value={propRationale}
                    onChange={e => setPropRationale(e.target.value)}
                    required
                    placeholder="立项依据"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                  />
                  <button
                    type="submit"
                    className="rounded-lg bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
                  >
                    提交立项并锁存 SHA-256 指纹
                  </button>
                </form>
              )}
            </div>

            {/* Approval & 3-bucket Execution Tracker */}
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 lg:col-span-6">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white">
                  立项审批台账与三口径执行追踪 · {proposals?.items.length ?? 0}
                </h2>
                <span className="text-xs text-slate-400">{proposals?.can_write ? '可读写' : '只读权限'}</span>
              </div>

              <div className="max-h-[520px] space-y-3 overflow-y-auto pr-1">
                {(proposals?.items || []).map(item => {
                  const exec = execMap[item.id];
                  const replayDiff = exec ? (exec.replay.adjusted_difference_yuan ?? exec.replay.constant_price_difference_yuan) : null;
                  return (
                    <div key={item.id} className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <strong className="text-xs text-white">{item.title}</strong>
                        <span className="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-300">
                          {STATUS_ZH[item.status] || item.status} · v{item.revision}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-400">
                        {item.actor} · {item.source === 'opsd' ? '德国三厂' : '自定义演练'} · 投入 {fmtYuan(item.total_upfront_yuan)} · 预计净收益 {fmtYuan(item.total_net_yuan)} ·{' '}
                        <span className="font-mono text-emerald-300">{item.portfolio_token.slice(0, 10)}</span>
                      </p>

                      {proposals?.can_write && item.status === 'proposed' && (
                        <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-slate-800 pt-2">
                          <input
                            value={reviewNote}
                            onChange={e => setReviewNote(e.target.value)}
                            placeholder="审批意见"
                            className="min-w-36 flex-1 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                          />
                          <button
                            type="button"
                            onClick={() => handleTransition(item.id, item.revision, 'approve')}
                            className="rounded-lg bg-emerald-500 px-3 py-1 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
                          >
                            批准
                          </button>
                          <button
                            type="button"
                            onClick={() => handleTransition(item.id, item.revision, 'reject')}
                            className="rounded-lg border border-slate-700 px-3 py-1 text-xs text-slate-300 hover:bg-slate-800"
                          >
                            退回
                          </button>
                        </div>
                      )}

                      {proposals?.can_write && item.status === 'approved' && item.source === 'opsd' && (
                        <div className="mt-2 space-y-2 border-t border-slate-800 pt-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <input
                              value={dispatchOwner}
                              onChange={e => setDispatchOwner(e.target.value)}
                              placeholder="负责人"
                              className="w-32 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                            />
                            <select
                              value={dispatchWindow}
                              onChange={e => setDispatchWindow(Number(e.target.value) as 1 | 7 | 14 | 28)}
                              className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                            >
                              <option value={7}>7 天演练</option>
                              <option value={1}>1 天演练</option>
                              <option value={14}>14 天演练</option>
                              <option value={28}>28 天演练</option>
                            </select>
                            <button
                              type="button"
                              onClick={() => handleDispatch(item.id, item.revision)}
                              className="rounded-lg bg-sky-500 px-3 py-1 text-xs font-semibold text-slate-950 hover:bg-sky-400"
                            >
                              原子一键下发各厂演练任务
                            </button>
                          </div>
                        </div>
                      )}

                      {item.status === 'approved' && item.source === 'custom' && (
                        <p className="mt-2 border-t border-slate-800 pt-2 text-[11px] text-amber-300">
                          自定义 10 万演练立项未绑定真实电表，按平台安全边界不支持自动下发至站点台账。
                        </p>
                      )}

                      {(item.status === 'approved' || item.status === 'dispatched') && (
                        <div className="mt-2 flex items-center justify-end border-t border-slate-800/70 pt-2">
                          <button
                            type="button"
                            onClick={() => {
                              setReplanProposalId(item.id);
                              setActiveTab('replan');
                            }}
                            className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-1 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/20"
                          >
                            执行偏差与重排 →
                          </button>
                        </div>
                      )}

                      {exec && (
                        <div className="mt-2 space-y-2 rounded-lg border border-slate-800 bg-slate-900/90 p-2.5 text-[11px]">
                          <div className="flex justify-between text-slate-300">
                            <span>执行追踪：{exec.progress.dispatched_count}/{exec.progress.selected_count} 已下发</span>
                            <span>已复核 {exec.progress.reviewed_count} · 取消 {exec.progress.cancelled_count}</span>
                          </div>
                          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
                            <div className="rounded bg-slate-950 p-1.5">
                              <div className="text-slate-400">锁定预计（非实测）</div>
                              <div className="font-semibold text-emerald-300">{fmtYuan(exec.expected.total_net_yuan)}</div>
                            </div>
                            <div className="rounded bg-slate-950 p-1.5">
                              <div className="text-slate-400">历史演练（不计实测）</div>
                              <div className="font-semibold text-sky-300">
                                {replayDiff == null ? '待复核' : fmtYuan(replayDiff)}
                              </div>
                            </div>
                            <div className="rounded bg-slate-950 p-1.5">
                              <div className="text-slate-400">现场核验实测</div>
                              <div className="font-semibold text-amber-300">
                                {exec.verified_actual.actual_saving_yuan == null
                                  ? '暂无核验数据'
                                  : fmtYuan(exec.verified_actual.actual_saving_yuan)}
                              </div>
                            </div>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
                {!proposals?.items.length && (
                  <p className="py-8 text-center text-xs text-slate-500">
                    尚未提交跨厂立项。在左侧求解最优组合后可提交审批。
                  </p>
                )}
              </div>
            </div>
          </section>
        )}
          </>
        )}

        {activeTab === 'replan' && user && !needsLogin && (
          <ReplanTab
            proposals={proposals?.items ?? []}
            initialProposalId={replanProposalId}
            onUnauthorized={() => setNeedsLogin(true)}
            onReplanApplied={loadProposalsAndExec}
          />
        )}

        {activeTab === 'equipment' && user && !needsLogin && (
          <EquipmentScheduleTab onUnauthorized={() => setNeedsLogin(true)} />
        )}

        {activeTab === 'mv' && user && !needsLogin && (
          <MvSummaryTab onUnauthorized={() => setNeedsLogin(true)} />
        )}

        {activeTab === 'uncertainty' && user && !needsLogin && (
          <UncertaintyTab
            proposals={proposals?.items ?? []}
            onUnauthorized={() => setNeedsLogin(true)}
            externalItems={externalUncertainty?.items ?? null}
            externalLabel={externalUncertainty?.label ?? null}
            onClearExternal={() => setExternalUncertainty(null)}
          />
        )}

        {activeTab === 'data' && user && !needsLogin && (
          <EnterpriseDataTab
            onUnauthorized={() => setNeedsLogin(true)}
            onImportToPortfolio={handleImportEnterprisePortfolio}
            onSendToUncertainty={handleSendEnterpriseUncertainty}
          />
        )}
      </main>

      {needsLogin && (
        <LoginDialog
          onSuccess={loggedInUser => {
            setUser(loggedInUser);
            setNeedsLogin(false);
            void bootstrap();
          }}
        />
      )}
    </div>
  );
}

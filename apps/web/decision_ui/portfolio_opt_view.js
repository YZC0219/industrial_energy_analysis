// Bilingual presentation for cross-plant energy investment portfolio optimization.
import {t} from './locale.js';
import {esc} from './evidence.js';
import {money, table} from './window_view.js';

const statusLabels = {
  selected: () => t('入选', 'Selected'),
  replaced_by_group: () => t('同组互斥未选', 'Replaced in group'),
  resource_constrained: () => t('资源受限未选', 'Resource capped'),
  review: () => t('超限待复核', 'Needs review'),
  incomplete: () => t('缺成本', 'Missing cost'),
  uneconomic: () => t('净收益非正', 'Non-positive'),
  unavailable: () => t('不可用', 'Unavailable'),
};

const reasonLabels = {
  group_exclusivity: () => t('同厂互斥', 'Same-site exclusive'),
  budget: () => t('预算不足', 'Budget'),
  staff: () => t('人员不足', 'Staff'),
  total_risk: () => t('总风险超限', 'Total risk'),
  max_projects: () => t('项目数上限', 'Max projects'),
  tradeoff: () => t('组合取舍', 'Trade-off'),
  lead_time: () => t('周期超限', 'Lead time'),
  risk: () => t('复核超限', 'Risk limit'),
  payback: () => t('回收期超限', 'Payback'),
  idle: () => t('停机未确认', 'Idle unconfirmed'),
  cost: () => t('缺成本', 'Missing cost'),
  uneconomic: () => t('净收益≤0', 'Net <= 0'),
  risk_adjusted_nonpositive: () => t('风险折减后≤0', 'Risk-adj <= 0'),
};

const fmtReason = list => (list || []).map(r => (reasonLabels[r] ? reasonLabels[r]() : r)).join(' · ') || '—';
const fmtStatus = code => statusLabels[code] ? statusLabels[code]() : code;
const fmtSite = id => id.startsWith('industrial') ? t('工厂 ', 'Site ') + id.slice(-1) : id;
const fmtTitle = row => t(row.title || row.id, row.title_en || row.title || row.id);
const fmtBinding = list => (list && list.length)
  ? list.map(r => reasonLabels[r] ? reasonLabels[r]() : r).join(' / ')
  : t('无资源瓶颈', 'No resource bottleneck');

export function portfolioOptView(result, defaults) {
  const isCustom = result.source === 'custom';
  const p = result.policy;
  const s = result.summary;
  const maxRisk = isCustom ? p.max_risk_hours : p.max_risk_hours;
  const note = t(result.note, result.note_en || result.note);

  const selectedRows = result.selected.map(r => [
    fmtSite(r.site),
    fmtTitle(r),
    money(r.upfront_yuan),
    money(r.net_yuan),
    `${r.staff}`,
    `${r.lead_days}d`,
    `${r.risk_hours}h`,
    r.payback_runs == null ? '—' : `${r.payback_runs}`,
  ]);

  const allRows = result.candidates.map(r => [
    fmtSite(r.site),
    fmtTitle(r),
    fmtStatus(r.status),
    r.upfront_yuan == null ? '—' : money(r.upfront_yuan),
    r.net_yuan == null ? '—' : money(r.net_yuan),
    r.staff == null ? '—' : `${r.staff}`,
    r.lead_days == null ? '—' : `${r.lead_days}d`,
    r.risk_hours == null ? '—' : `${r.risk_hours}h`,
    fmtReason(r.reasons),
  ]);

  const modeControls = isCustom ? '' : `
    <div class="op-pair">
      <label>${t('预测日期 · UTC', 'Forecast date · UTC')}<input type="date" name="date_utc" value="${esc(result.date_utc)}" required></label>
      <label>${t('预测模式', 'Forecast mode')}<select name="mode">
        <option value="auto"${result.mode === 'auto' ? ' selected' : ''}>${t('自动选模', 'Auto model')}</option>
        <option value="baseline"${result.mode === 'baseline' ? ' selected' : ''}>${t('四周中位数', '4-week median')}</option>
      </select></label>
    </div>
    <div class="op-pair">
      <label>${t('试算次数', 'Comparable runs')}<input type="number" name="runs" min="1" max="10000" step="1" value="${esc(String(result.runs ?? 12))}" required></label>
      <label>${t('最长回本次数', 'Max payback runs')}<input type="number" name="max_payback_runs" min="0" max="10000" step="1" value="${esc(String(p.max_payback_runs ?? 6))}" required></label>
    </div>`;

  const idleCheck = isCustom ? '' : `
    <label class="op-check"><input type="checkbox" name="confirm_idle"${result.candidates.some(c => c.requires_idle_confirm && c.confirm_idle) ? ' checked' : ''}>
      ${t('确认允许停机方案参与组合（需现场核实可停机、无需补产）', 'Allow idle-shutdown options (requires field confirmation)')}</label>`;

  const siteErrs = result.site_errors && Object.keys(result.site_errors).length
    ? `<p class="period-warning">${t('部分站点该日缺少完整预测已跳过：', 'Skipped sites with incomplete forecast on this date: ')}${esc(Object.entries(result.site_errors).map(([k, v]) => `${fmtSite(k)} (${v})`).join(', '))}</p>`
    : '';

  return `<div class="op-opt-switch" role="group" aria-label="${t('组合优化数据源', 'Portfolio source')}">
    <button type="button" id="opOptModeOpsd" class="${isCustom ? 'secondary' : 'primary'}" aria-pressed="${!isCustom}">${t('德国三厂实测数据', 'German 3-site data')}</button>
    <button type="button" id="opOptModeCustom" class="${isCustom ? 'primary' : 'secondary'}" aria-pressed="${isCustom}">${t('10 万元多厂预算演练', 'CNY 100k multi-plant demo')}</button>
  </div>
  <p class="op-hint">${esc(note)}</p>
  <form id="opOptForm">
    <input type="hidden" name="source" value="${esc(result.source)}">
    ${modeControls}
    <div class="op-pair">
      <label>${t('总投资预算（元）', 'Total budget (CNY)')}<input type="number" name="budget_yuan" min="0" max="1000000000" step="0.01" value="${esc(String(p.budget_yuan))}" required></label>
      <label>${t('可用实施人员（人）', 'Staff limit')}<input type="number" name="staff_limit" min="0" max="10000" step="1" value="${esc(String(p.staff_limit))}" required></label>
    </div>
    <div class="op-pair">
      <label>${t('最长实施周期（天）', 'Max lead time (days)')}<input type="number" name="max_lead_days" min="0" max="3650" step="1" value="${esc(String(p.max_lead_days))}" required></label>
      <label>${t('单方案最大复核风险（小时）', 'Max risk per plan (h)')}<input type="number" name="max_risk_hours" min="0" max="${isCustom ? 10000 : 96}" step="1" value="${esc(String(maxRisk))}" required></label>
    </div>
    <div class="op-pair">
      <label>${t('组合总风险上限（小时）', 'Portfolio risk cap (h)')}<input type="number" name="max_total_risk_hours" min="0" max="100000" step="1" value="${esc(String(p.max_total_risk_hours ?? ''))}"></label>
      <label>${t('最多同时实施项目数', 'Max concurrent projects')}<input type="number" name="max_projects" min="1" max="100" step="1" value="${esc(String(p.max_projects ?? ''))}"></label>
    </div>
    ${idleCheck}
    <div class="op-submit">
      <button type="button" id="opOptReset" class="secondary">${t('恢复默认条件', 'Reset defaults')}</button>
      <button type="submit" id="opOptRun" class="primary">${t('求解最优组合', 'Optimize portfolio')}</button>
    </div>
  </form>
  ${siteErrs}
  <section id="opOptResult" aria-label="${t('最优组合结果', 'Optimal portfolio result')}">
    <div class="op-benefits op-opt-kpis" aria-live="polite">
      <div>${t('预计组合净收益', 'Projected net savings')}<strong id="opOptNet">${money(s.total_net_yuan)}</strong>
        ${t(`入选 ${s.selected_count} / ${s.eligible_count} 个合规候选`, `${s.selected_count} of ${s.eligible_count} eligible selected`)}</div>
      <div>${t('预算占用', 'Budget used')}<strong id="opOptBudget">${money(s.total_upfront_yuan)}</strong>
        ${t(`占比 ${s.budget_utilization_pct}% · 余 ${money(s.remaining_budget_yuan)}`, `${s.budget_utilization_pct}% used · ${money(s.remaining_budget_yuan)} left`)}</div>
      <div>${t('人员占用', 'Staff used')}<strong id="opOptStaff">${s.total_staff} / ${p.staff_limit}</strong>
        ${t(`最长周期 ${s.max_lead_days} 天`, `Max lead ${s.max_lead_days}d`)}</div>
      <div>${t('组合复核风险', 'Total risk')}<strong id="opOptRisk">${s.total_risk_hours} h</strong>
        ${esc(fmtBinding(s.binding_constraints))}</div>
    </div>
    <p class="op-hint">${t('仅用于投资决策试算，不控制现场设备；预计收益不计入已核验台账。',
      'Decision support only (no device control). Projected estimates are kept separate from verified actuals.')}</p>
    <div class="op-intro"><strong>${t('推荐入选方案组合', 'Recommended portfolio')}</strong>
      <span>${result.assumption_source === 'example' ? t('示例成本与人力假设', 'Illustrative assumptions') : t('录入参数', 'Entered assumptions')}</span></div>
    ${selectedRows.length
      ? table(
          [t('工厂', 'Site'), t('方案', 'Plan'), t('一次投入', 'Upfront'), t('预计净收益', 'Net'),
           t('人员', 'Staff'), t('周期', 'Lead'), t('风险', 'Risk'), t('回本次数', 'Payback')],
          selectedRows,
          'opOptSelected'
        )
      : `<p class="op-hint" role="status">${t('当前约束条件下没有可入选的正收益组合，可适当放宽预算、人力或风险上限后重算。',
          'No positive-net portfolio satisfies the current limits. Relax budget, staff or risk caps and recalculate.')}</p>`}
    <details id="opOptAll"><summary>${t('查看全部候选方案与筛除原因', 'Inspect all candidates and exclusion reasons')} · ${s.candidate_count}</summary>
      ${table(
        [t('工厂', 'Site'), t('方案', 'Plan'), t('状态', 'Status'), t('投入', 'Upfront'),
         t('预计净收益', 'Net'), t('人员', 'Staff'), t('周期', 'Lead'), t('风险', 'Risk'), t('说明', 'Reason')],
        allRows,
        'opOptCandidates'
      )}
    </details>
  </section>`;
}

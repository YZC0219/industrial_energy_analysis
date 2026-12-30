// Bilingual presentation for cross-plant energy investment portfolio optimization.
import {t} from './locale.js';
import {esc} from './evidence.js';
import {money, table} from './window_view.js';
import {daySpan, planTitle as fmtTitle, modeName, scheduleView, frontierView} from './portfolio_plan_view.js';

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
  group_exclusivity: () => t('同组已有入选项目', 'Group already selected'),
  schedule: () => t('排期内无连续人手', 'No feasible crew window'),
  budget: () => t('预算不足', 'Budget'),
  staff: () => t('人员不足', 'Staff'),
  total_risk: () => t('总风险超限', 'Total risk'),
  max_projects: () => t('项目数上限', 'Max projects'),
  tradeoff: () => t('组合取舍', 'Trade-off'),
  lead_time: () => t('周期超限', 'Lead time'),
  risk: () => t('复核超限', 'Risk limit'),
  payback: () => t('回收期超限', 'Payback'),
  unknown_date: () => t('当日无电表记录', 'No meter record'),
  missing_history: () => t('历史读数不足', 'Insufficient history'),
  estimated_history: () => t('历史读数包含估算值', 'Estimated readings in history'),
  empty_profile: () => t('无法建立负荷曲线', 'No load profile'),
  missing_prices: () => t('分时电价不完整', 'Incomplete hourly prices'),
  idle: () => t('停机未确认', 'Idle unconfirmed'),
  cost: () => t('缺成本', 'Missing cost'),
  uneconomic: () => t('净收益≤0', 'Net <= 0'),
  risk_adjusted_nonpositive: () => t('风险折减后≤0', 'Risk-adj <= 0'),
};

const fmtReason = list => (list || []).map(r => (reasonLabels[r] ? reasonLabels[r]() : r)).join(' · ') || '—';
const fmtStatus = code => statusLabels[code] ? statusLabels[code]() : code;
const fmtSite = id => /^industrial[123]$/.test(id) ? t('工厂 ', 'Site ') + id.slice(-1) : id;
const optionTitle = row => fmtTitle(row).replace(/^(?:工厂|Site) \d · /, '');
const fmtBinding = list => (list && list.length)
  ? list.map(r => reasonLabels[r] ? reasonLabels[r]() : r).join(' / ')
  : t('无资源瓶颈', 'No resource bottleneck');

function replayLink(site, date, mode, key) {
  const params = new URLSearchParams({source:'opsd', site, date, mode, view:'shift', lang:t('zh','en')});
  if (key) params.set('scenario', key);
  return esc('/decisions?' + params);
}

function customEditor(projects) {
  const rows = projects.map((p, idx) => `<tr>
    <td>${esc(p.site)}</td><td>${esc(p.group || p.site)}</td><td>${esc(t(p.title, p.title_en || p.title))}</td>
    <td>${esc(money(p.upfront_yuan))}</td><td>${esc(money(p.net_yuan))}</td>
    <td>${p.staff}</td><td>${p.lead_days}d</td><td>${p.risk_hours}h</td>
    <td><button type="button" class="secondary op-del-proj" data-del-project="${idx}"${projects.length <= 1 ? ' disabled' : ''}>${t('移除', 'Remove')}</button></td>
  </tr>`).join('');
  return `<details id="opOptEditor"><summary>${t('编辑自定义候选项目', 'Edit custom candidate projects')} · ${projects.length}</summary>
    <div class="op-csv-bar">
      <a id="opOptBlankCsv" class="op-jump" href="/api/v2/decisions/opsd/portfolio/template.csv" download>${t('下载空白模板 CSV ↓', 'Blank CSV template ↓')}</a>
      <a id="opOptSampleCsv" class="op-jump" href="/api/v2/decisions/opsd/portfolio/template.csv?sample=true" download>${t('下载 10 万示例 CSV ↓', 'Sample 100k CSV ↓')}</a>
      <label class="op-csv-upload">${t('批量导入项目 CSV', 'Import projects CSV')}<input type="file" id="opOptCsvFile" accept=".csv"></label>
    </div>
    <div class="table-wrap" tabindex="0"><table id="opOptProjectList">
      <thead><tr><th>${t('工厂', 'Site')}</th><th>${t('互斥组', 'Group')}</th><th>${t('项目名称', 'Project')}</th>
        <th>${t('投入', 'Upfront')}</th><th>${t('预计净收益', 'Net')}</th><th>${t('人员', 'Staff')}</th>
        <th>${t('周期', 'Lead')}</th><th>${t('风险', 'Risk')}</th><th>${t('操作', 'Action')}</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    <form id="opOptAddForm" class="op-add-form">
      <div class="op-pair">
        <label>${t('工厂编号', 'Site ID')}<input name="site" maxlength="32" value="P04" required></label>
        <label>${t('互斥组（同组最多选一项）', 'Exclusivity group')}<input name="group" maxlength="32" value="P04:solar" required></label>
      </div>
      <label>${t('项目名称', 'Project title')}<input name="title" maxlength="120" placeholder="${t('如：四厂屋顶光伏并网改造', 'e.g. Plant 4 Rooftop PV') }" required></label>
      <div class="op-pair">
        <label>${t('一次投入（元）', 'Upfront (CNY)')}<input type="number" name="upfront_yuan" min="0" step="0.01" value="15000" required></label>
        <label>${t('预计净收益（元）', 'Projected net (CNY)')}<input type="number" name="net_yuan" step="0.01" value="32000" required></label>
      </div>
      <div class="op-pair">
        <label>${t('所需人员（人）', 'Staff')}<input type="number" name="staff" min="0" max="1000" step="1" value="1" required></label>
        <label>${t('实施周期（天）', 'Lead days')}<input type="number" name="lead_days" min="0" max="3650" step="1" value="12" required></label>
      </div>
      <div class="op-pair">
        <label>${t('复核风险（小时）', 'Risk hours')}<input type="number" name="risk_hours" min="0" max="1000" step="1" value="4" required></label>
        <label>${t('回本次数', 'Payback runs')}<input type="number" name="payback_runs" min="0" max="1000" step="1" value="4"></label>
      </div>
      <div class="op-submit"><button type="submit" id="opOptAddBtn" class="secondary">${t('＋ 加入候选并重算', '+ Add project & optimize')}</button></div>
    </form>
  </details>`;
}

function selectedTable(result) {
  const isOpsd = result.source === 'opsd';
  const columns = [t('工厂', 'Site'), t('方案', 'Plan'), t('一次投入', 'Upfront'), t('预计净收益', 'Net'),
    t('人员', 'Staff'), t('实施日', 'Workdays'), t('风险', 'Risk'), t('回本次数', 'Payback')];
  if (isOpsd) columns.push(t('执行联动', 'Action'));
  const rows = result.selected.map(r => {
    const name = isOpsd ? optionTitle(r) : fmtTitle(r);
    const values = [esc(fmtSite(r.site)), esc(name), money(r.upfront_yuan), money(r.net_yuan),
      r.staff, daySpan(r), `${r.risk_hours} h`, r.payback_runs ?? '—'];
    if (isOpsd) values.push(`<a class="op-jump" href="${replayLink(r.site, result.date_utc, result.mode, r.option_key)}&amp;priority=1" target="_blank" rel="noopener">${t('查看逐时 ↗', 'Hourly plan ↗')}</a>`);
    return `<tr>${values.map((v,i)=>`<td data-label="${columns[i]}">${v}</td>`).join('')}</tr>`;
  }).join('');
  return `<div class="table-wrap op-chosen" tabindex="0"><table id="opOptSelected">
    <thead><tr>${columns.map(v=>`<th scope="col">${v}</th>`).join('')}</tr></thead>
    <tbody>${rows}</tbody>
  </table></div>`;
}

const propStatusLabels = {
  proposed: () => t('待审批', 'Proposed'),
  approved: () => t('已批准', 'Approved'),
  dispatched: () => t('已下发', 'Dispatched'),
  rejected: () => t('已退回', 'Rejected'),
  withdrawn: () => t('已撤回', 'Withdrawn'),
};

const stageLabels = {
  not_dispatched: () => t('未下发', 'Not dispatched'),
  assigned: () => t('已分派', 'Assigned'),
  in_progress: () => t('执行中', 'In progress'),
  implemented: () => t('已实施', 'Implemented'),
  reviewed: () => t('已复核', 'Reviewed'),
  cancelled: () => t('已取消', 'Cancelled'),
  missing: () => t('记录缺失', 'Missing'),
  mismatch: () => t('关联异常', 'Mismatch'),
};

export function executionSection(exec) {
  if (!exec) return `<div class="op-exec-box" role="status">
    ${t('暂时无法读取执行进度。', 'Execution status is unavailable.')}
    <button type="button" class="secondary op-reload-exec">${t('重新读取', 'Retry')}</button>
  </div>`;
  const pr = exec.progress || {};
  const rp = exec.replay || {};
  const va = exec.verified_actual || {};
  const replayYuan = rp.adjusted_difference_yuan ?? rp.constant_price_difference_yuan;
  const replayText = replayYuan == null
    ? t('待演练复核（不计入实测）', 'Pending replay review (not credited)')
    : `${money(replayYuan)} · ${t('历史对比，不计入实测', 'Replay only, not credited')}`;
  const actualText = va.actual_saving_yuan == null
    ? t('暂无已核验现场收益', 'No verified field actuals')
    : money(va.actual_saving_yuan);
  const mode = exec.mode || 'auto';
  const rows = (exec.items || []).map(it => {
    const stageText = stageLabels[it.tracking_stage] ? stageLabels[it.tracking_stage]() : it.tracking_stage;
    const linked = exec.date_utc && /^[0-9a-f]{32}$/.test(it.task_id) &&
      !['missing', 'mismatch', 'not_dispatched'].includes(it.tracking_stage);
    const href = linked ? replayLink(it.site, exec.date_utc, mode, it.option_key) + '#task-' + it.task_id : '';
    return `<li class="op-exec-row" data-exec-site="${esc(it.site)}" data-exec-stage="${esc(it.tracking_stage)}">
      <span><strong>${esc(fmtSite(it.site))}</strong> · ${esc(optionTitle(it))}</span>
      <span class="op-exec-meta">
        <span class="op-state" data-state="${esc(it.tracking_stage)}">${esc(stageText)}</span>
        ${it.owner ? `<span>${esc(it.owner)}</span>` : ''}
        ${it.start_day != null ? `<span>${it.execution_plan ? t('立项', 'Approved') : t('计划', 'Plan')} ${daySpan(it)}</span>` : ''}
        ${it.execution_plan ? `<strong>${t('当前', 'Current')} · ${it.execution_plan.deferred ? t('暂缓', 'On hold') : esc(daySpan(it.execution_plan))}</strong>` : ''}
        ${it.window_days ? `<span>${t('核验', 'Review')} ${it.window_days} ${t('天', it.window_days === 1 ? 'day' : 'days')}</span>` : ''}
        ${href ? `<a class="op-jump" href="${href}" target="_blank" rel="noopener">${t('查看站点任务 ↗', 'View task ↗')}</a>` : ''}
      </span>
    </li>`;
  }).join('');

  return `<div class="op-exec-box" data-exec-proposal="${esc(exec.proposal_id)}">
    <div class="op-intro">
      <strong>${t('执行追踪', 'Execution tracker')} · ${pr.dispatched_count ?? 0}/${pr.selected_count ?? 0}</strong>
      <span>${t(`已复核 ${pr.reviewed_count ?? 0} · 已取消 ${pr.cancelled_count ?? 0}`, `Reviewed ${pr.reviewed_count ?? 0} · Cancelled ${pr.cancelled_count ?? 0}`)}</span>
    </div>
    <div class="op-exec-kpis">
      <div>${t('锁定预计（非实测）', 'Locked estimate')}: <strong>${esc(money(exec.expected.total_net_yuan))}</strong></div>
      <div>${t('演练历史对比', 'Replay comparison')}: <strong>${esc(replayText)}</strong></div>
      <div>${t('现场核验实测', 'Verified field')}: <strong>${esc(actualText)}</strong></div>
    </div>
    <ul class="op-exec-list">${rows}</ul>
  </div>`;
}

function approvalSection(result, proposalsState, executionMap = {}) {
  const items = proposalsState?.items || [];
  const canWrite = proposalsState?.can_write === true;
  const subject = proposalsState?.subject || '';
  const defaultTitle = result.source === 'custom'
    ? t('多厂节能组合立项', 'Multi-plant portfolio proposal')
    : t(`${result.date_utc} 三厂组合立项`, `${result.date_utc} 3-site portfolio`);

  const submitForm = canWrite && result.summary.selected_count > 0 && result.summary.secondary_optimal ? `<details id="opOptProposeBox">
    <summary>${t('提交当前最优组合立项审批', 'Submit optimal portfolio for approval')}</summary>
    <form id="opOptProposeForm" class="op-add-form">
      <div class="op-pair">
        <label>${t('立项标题', 'Proposal title')}<input name="title" maxlength="64" value="${esc(defaultTitle)}" required></label>
        <label>${t('提交人', 'Proposer')}<input name="actor" maxlength="64" required ${subject ? `readonly value="${esc(subject)}"` : `placeholder="${t('姓名或班组', 'Name or team')}"`}></label>
      </div>
      <label>${t('立项依据与说明', 'Rationale')}<textarea name="rationale" maxlength="1200" rows="2" required placeholder="${t('说明预算依据、实施排期与风险确认情况', 'Summarize budget, schedule and risk checks')}"></textarea></label>
      <div class="op-submit"><button type="submit" id="opOptProposeBtn" class="primary">${t('提交审批并锁存指纹', 'Submit & lock snapshot')}</button></div>
    </form>
  </details>` : '';

  const cards = items.map(item => {
    const canApprove = canWrite && item.status === 'proposed';
    const canWithdraw = canWrite && (item.status === 'proposed' || item.status === 'approved');
    const canDispatch = canWrite && item.status === 'approved' && item.source === 'opsd';
    const actions = (canApprove || canWithdraw) ? `<form class="op-prop-form" data-prop-id="${esc(item.id)}" data-prop-rev="${item.revision}">
      <div class="op-pair">
        <label>${t('审批人', 'Reviewer')}<input name="actor" maxlength="64" required ${subject ? `readonly value="${esc(subject)}"` : `placeholder="${t('审批人姓名', 'Reviewer')}"`}></label>
        <label>${t('审批意见', 'Note')}<input name="note" maxlength="200" required placeholder="${t('填写审批或撤回说明', 'Decision note')}"></label>
      </div>
      <div class="op-frontier-pills">
        ${canApprove ? `<button type="submit" name="operation" value="approve" class="primary">${t('批准', 'Approve')}</button>
          <button type="submit" name="operation" value="reject" class="secondary">${t('退回', 'Reject')}</button>` : ''}
        ${canWithdraw ? `<button type="submit" name="operation" value="withdraw" class="secondary">${t('撤回', 'Withdraw')}</button>` : ''}
      </div>
    </form>` : '';
    const dispatchBox = canDispatch ? `<details class="op-dispatch-box" data-dispatch-box="${esc(item.id)}">
      <summary>${t('一键下发各厂整改演练任务', 'Dispatch approved portfolio to site tasks')}</summary>
      <form class="op-dispatch-form" data-prop-id="${esc(item.id)}" data-prop-rev="${item.revision}">
        <p class="op-hint">${t('按历史对比演练下发至各入选电表台账，绝不伪造现场读数或污染实测收益。',
          'Dispatches historical-replay rehearsal tasks to each selected meter ledger without fabricating field actuals.')}</p>
        <div class="op-pair">
          <label>${t('下发负责人', 'Owner')}<input name="owner" maxlength="64" required placeholder="${t('班组或负责人', 'Owner or team')}"></label>
          <label>${t('核验周期', 'Review window')}<select name="window_days">
            <option value="7" selected>${t('7 天（多日演练）', '7 days (multi-day)')}</option>
            <option value="1">${t('1 天（单日演练）', '1 day (single-day)')}</option>
            <option value="14">${t('14 天（多日演练）', '14 days (multi-day)')}</option>
            <option value="28">${t('28 天（多日演练）', '28 days (multi-day)')}</option>
          </select></label>
        </div>
        <div class="op-pair">
          <label>${t('执行人', 'Actor')}<input name="actor" maxlength="64" required ${subject ? `readonly value="${esc(subject)}"` : `placeholder="${t('操作人', 'Actor')}"`}></label>
          <label>${t('截止日（可选，默认演练时间轴）', 'Due date (optional, replay timeline)')}<input type="date" name="due_date"></label>
        </div>
        <label>${t('下发说明', 'Dispatch note')}<input name="note" maxlength="200" value="${esc(t('按已批准跨厂投资组合一键下发各厂历史对比演练任务', 'Batch dispatch from approved cross-plant portfolio'))}" required></label>
        <div class="op-submit"><button type="submit" class="primary">${t('原子下发至各入选工厂', 'Dispatch atomically to sites')}</button></div>
      </form>
    </details>` : '';
    const execHtml = item.status === 'dispatched' ? executionSection(executionMap[item.id]) : '';
    return `<div class="op-prop-card" tabindex="-1" data-proposal="${esc(item.id)}" data-status="${esc(item.status)}">
      <div class="op-intro">
        <strong>${esc(item.title)}</strong>
        <span class="op-state" data-state="${esc(item.status)}">${esc(propStatusLabels[item.status] ? propStatusLabels[item.status]() : item.status)} · v${item.revision}</span>
      </div>
      <p class="op-hint">${esc(item.actor)} · ${t(`入选 ${item.selected_count} 项`, `${item.selected_count} selected`)} ·
        ${t('投入 ', 'Upfront ')}${esc(money(item.total_upfront_yuan))} · ${t('预计净收益 ', 'Net ')}${esc(money(item.total_net_yuan))} ·
        ${modeName(item.schedule_mode)} · ${t('峰值 ', 'Peak ')}${item.peak_staff ?? item.total_staff} · <span class="op-token">${esc(item.portfolio_token.slice(0, 10))}</span></p>
      ${item.staff_days != null ? `<details class="op-locked" data-locked-plan="${esc(item.id)}">
        <summary>${t('查看立项时的人员排期', 'View submitted crew schedule')}</summary>
        <div aria-live="polite"></div>
      </details>` : ''}
      ${item.staff_days != null && ['approved','dispatched'].includes(item.status) ? `<div class="rp-entry">
        <button type="button" class="secondary" data-replan>${t('执行偏差与重排','Review & reschedule')}</button>
        <span>${item.replan_count ? t(`已调整 ${item.replan_count} 次 · 可查历史版本`,`${item.replan_count} revisions · View history`)
          : t('核对开工日、人手和预计收益','Check start dates, crews and returns')}</span>
      </div>` : ''}
      ${actions}
      ${dispatchBox}
      ${execHtml}
    </div>`;
  }).join('');

  return `${submitForm}
  <section id="opOptProposals" class="op-proposals" aria-label="${t('投资组合审批台账', 'Portfolio approval ledger')}">
    <div class="op-intro"><strong>${t('投资组合审批台账', 'Portfolio approval ledger')} · ${items.length}</strong>
      <span>${canWrite ? t('本地 SQLite 留痕', 'Local SQLite ledger') : t('只读', 'Read only')}</span></div>
    ${items.length ? cards : `<p class="op-hint">${t('尚未提交跨厂组合立项。求解满意后可展开上方表单提交审批。', 'No portfolio proposals yet. Submit the optimal portfolio above for approval.')}</p>`}
  </section>`;
}

export function portfolioOptView(result, defaults, customProjects = [], proposalsState = null, executionMap = {}) {
  const isCustom = result.source === 'custom';
  const p = result.policy;
  const s = result.summary;
  const note = t(result.note, result.note_en || result.note);

  const allRows = result.candidates.map(r => [
    fmtSite(r.site),
    fmtTitle(r),
    fmtStatus(r.status),
    r.upfront_yuan == null ? '—' : money(r.upfront_yuan),
    r.net_yuan == null ? '—' : money(r.net_yuan),
    money(r.risk_adjusted_utility_yuan),
    r.staff == null ? '—' : `${r.staff}`,
    r.lead_days == null ? '—' : `${r.lead_days}d`,
    r.risk_hours == null ? '—' : `${r.risk_hours}h`,
    fmtReason(r.reasons),
  ]);

  const limits = [
    ['budget_yuan', t('总预算（元）', 'Budget (CNY)'), 1000000000, '0.01'],
    ['staff_limit', t('每日可用人数', 'Staff per day'), 10000],
    ['max_lead_days', t('排期窗口（天）', 'Window (days)'), 3650],
    ['max_projects', t('入选项目总数上限', 'Max projects in total'), 100, '1', 1, true],
    ['max_risk_hours', t('单项风险上限（时）', 'Risk per plan (h)'), isCustom ? 10000 : 96],
    ['max_total_risk_hours', t('总风险上限（时）', 'Total risk (h)'), 100000, '1', 0, true],
    ['risk_penalty_yuan', t('风险折减（元/时）', 'Risk cost (CNY/h)'), 1000000000, '0.01'],
    ['max_payback_runs', t('最多回本次数', 'Max payback runs'), 10000, '1', 0, true],
  ].map(([key,label,max,step='1',min=0,optional=false]) => `<label>${label}
      <input type="number" name="${key}" min="${min}" max="${max}" step="${step}" value="${p[key] ?? ''}"
        ${optional ? `placeholder="${t('不限','No cap')}"` : 'required'}></label>`).join('');
  const modeControls = isCustom ? '' : `
    <div class="op-forecast-settings">
      <label>${t('预测日期 · UTC', 'Forecast date · UTC')}<input type="date" name="date_utc" value="${esc(result.date_utc)}" required></label>
      <label>${t('试算次数', 'Runs')}<input type="number" name="runs" min="1" max="10000" step="1" value="${result.runs}" required></label>
    </div>
    <label>${t('预测模式', 'Forecast mode')}<select name="mode">
      <option value="auto"${result.mode === 'auto' ? ' selected' : ''}>${t('自动选模', 'Auto model')}</option>
      <option value="baseline"${result.mode === 'baseline' ? ' selected' : ''}>${t('四周中位数', '4-week median')}</option>
    </select></label>
    <label class="op-check"><input type="checkbox" name="confirm_idle"${result.confirm_idle ? ' checked' : ''}>
      ${t('已核实可停机且无需补产，纳入停机方案', 'Include shutdowns after confirming no make-up production is needed')}</label>`;
  const siteErrs = Object.entries(result.site_errors || {});
  const staggered = p.schedule_mode === 'staggered';
  const price = p.risk_penalty_yuan;

  const basis = isCustom ? t('按录入的投入、用人和工期计算。', 'Uses entered costs, staff and durations.')
    : t(`${result.date_utc} · 冻结预测 · ${result.runs} 次试算。投入、人手与工期采用示例值。`,
      `${result.date_utc} · Frozen forecasts · ${result.runs} runs. Costs, staffing and durations are examples.`);
  return `<div class="op-opt-switch" role="group" aria-label="${t('组合优化数据源', 'Portfolio source')}">
    <button type="button" id="opOptModeOpsd" class="${isCustom ? 'secondary' : 'primary'}" aria-pressed="${!isCustom}">${t('德国三厂 · OPSD', 'German sites · OPSD')}</button>
    <button type="button" id="opOptModeCustom" class="${isCustom ? 'primary' : 'secondary'}" aria-pressed="${isCustom}">${t('自定义多厂项目', 'Custom projects')}</button>
    <span>${esc(basis)}</span>
  </div>
  ${isCustom ? customEditor(customProjects) : ''}
  <div id="opOptLayout">
    <details id="opOptSettings"${window.matchMedia('(min-width: 980px)').matches ? ' open' : ''}>
      <summary>${t('调整条件', 'Edit constraints')}<span>${money(p.budget_yuan)} · ${modeName(p.schedule_mode)}</span></summary>
      <form id="opOptForm">
        <input type="hidden" name="source" value="${esc(result.source)}">
        <label>${t('人员安排', 'Crew policy')}<select name="schedule_mode" aria-describedby="opOptModeHint">
          <option value="parallel"${staggered ? '' : ' selected'}>${t('同时开工', 'Parallel starts')}</option>
          <option value="staggered"${staggered ? ' selected' : ''}>${t('错峰开工 · 跨厂共用人员', 'Staggered starts · shared crew')}</option>
        </select></label>
        <p id="opOptModeHint"></p>
        <div class="op-pair">${limits}</div>
        ${modeControls}
        <div class="op-submit">
          <button type="button" id="opOptReset" class="secondary">${t('恢复示例', 'Reset example')}</button>
          <button type="submit" id="opOptRun" class="primary">${t('求解最优组合', 'Optimize portfolio')}</button>
        </div>
      </form>
    </details>
    <section id="opOptResult" aria-label="${t('组合试算结果', 'Portfolio results')}">
      ${result.fallbackFrom ? `<p class="op-warning">${esc(result.fallbackFrom)} ${t('没有可用预测，已显示示例日期 ', 'has no forecasts. Showing example date ')}${esc(result.date_utc)}</p>` : ''}
      <p id="opOptDirty" class="op-warning" role="status" hidden>${t('条件已修改，以下仍是上次结果。请重新求解后再导出或提交。',
       'Inputs changed. These are previous results. Recalculate before exporting or submitting.')}</p>
      ${siteErrs.length ? `<p class="op-warning" id="opSkippedSites">${t('本次未纳入 ', 'Excluded from this calculation ')}${esc(siteErrs.map(([k,v]) => `${fmtSite(k)} (${fmtReason([v])})`).join(t('、', ', ')))}</p>` : ''}
      <div class="op-opt-kpis" aria-live="polite">
        <div>${t('预计净收益', 'Projected net')}<strong id="opOptNet">${money(s.total_net_yuan)}</strong>
          ${t(`候选 ${s.candidate_count} 项 · 初筛通过 ${s.eligible_count} 项 · 入选 ${s.selected_count} 项`,
              `${s.candidate_count} candidates · ${s.eligible_count} eligible · ${s.selected_count} selected`)}</div>
        <div>${t('一次投入', 'Upfront')}<strong id="opOptBudget">${money(s.total_upfront_yuan)}</strong>
          ${t(`余 ${money(s.remaining_budget_yuan)}`, `${money(s.remaining_budget_yuan)} left`)}</div>
        <div>${t('高峰用人', 'Peak staff')}<strong id="opOptStaff">${s.peak_staff} / ${p.staff_limit}</strong>
          ${t(`用时 ${s.completion_days} / ${p.max_lead_days} 天`, `${s.completion_days} / ${p.max_lead_days} days`)}</div>
        <div>${t('复核风险', 'Review risk')}<strong id="opOptRisk">${s.total_risk_hours} h</strong>
          ${p.max_total_risk_hours == null ? t('未设总上限', 'Uncapped') : t(`上限 ${p.max_total_risk_hours} h`, `Limit ${p.max_total_risk_hours} h`)}</div>
      </div>
      ${price > 0 ? `<div id="opOptUtility">${t('折减后净收益', 'Risk-adjusted net')} <strong>${money(s.risk_adjusted_utility_yuan)}</strong>
        <span>${money(s.total_net_yuan)} − ${money(price)} × ${s.total_risk_hours} h</span></div>` : ''}
      ${scheduleView(result, true)}
      <div class="op-intro"><strong>${t('入选方案', 'Selected projects')}</strong>
        <span class="op-export-btns">
          <button type="button" id="opOptExportCsv" class="secondary">${t('方案 CSV ↓', 'Plans CSV ↓')}</button>
          <button type="button" id="opOptExportJson" class="secondary">${t('审批快照 JSON ↓', 'Snapshot JSON ↓')}</button>
        </span></div>
      ${selectedRowsCount(result)}
      <p class="op-hint">${t('本页不控制现场设备，预计收益不计入实测。','Estimates only, no device control or credit to verified savings.')}
        <span id="opOptToken" class="op-token">${esc(result.portfolio_token.slice(0,12))}</span></p>
      <details id="opOptAll"><summary>${t('核对候选与落选原因', 'Candidates and exclusions')} · ${s.candidate_count}</summary>
        <p>${t('先比较风险折减后净收益。同收益时，依次选择复核风险低、投入少、项目工期合计短的组合。', 'Maximize risk-adjusted net. Break ties by lower risk, upfront cost, then sum of project durations.')}</p>
        <p>${esc(note)} ${esc(fmtBinding(s.binding_constraints))}</p>
        ${table([t('工厂', 'Site'), t('方案', 'Plan'), t('状态', 'Status'), t('投入', 'Upfront'), t('预计净收益', 'Net'),
          t('折减后', 'Adjusted'), t('人员', 'Staff'), t('周期', 'Lead'), t('风险', 'Risk'), t('说明', 'Reason')], allRows, 'opOptCandidates')}
      </details>
      ${frontierView(result)}
    </section>
  </div>
  ${approvalSection(result, proposalsState, executionMap)}`;
}

function selectedRowsCount(result) {
  return result.selected.length
    ? selectedTable(result)
    : `<p class="op-hint" role="status">${t('当前约束条件下没有可入选的正收益组合，可适当放宽预算、人力或风险上限后重算。',
        'No positive-net portfolio satisfies the current limits. Relax budget, staff or risk caps and recalculate.')}</p>`;
}

function csvCell(value) {
  let text = value == null ? '' : String(value);
  if (/^[=+\-@\t\r]/.test(text) && !/^-?\d+(\.\d+)?$/.test(text)) text = "'" + text;
  return `"${text.replace(/"/g, '""')}"`;
}

export function exportPortfolioJson(result) {
  // Keep all token-bound fields, including the forecast basis, runs and crew plan.
  // The extra CSV project list is a duplicate of the screened candidate inputs.
  const {projects, ...snapshot} = result;
  const stamp = result.date_utc || 'custom';
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(snapshot, null, 2)], {type: 'application/json;charset=utf-8'}));
  link.download = `EnergyTrace-portfolio-snapshot-${result.source}-${stamp}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}

export function exportPortfolioCsv(result) {
  const headers = ['id', 'site', 'group', 'title', 'status', 'selected', 'upfront_yuan', 'net_yuan',
    'staff', 'lead_days', 'risk_hours', 'payback_runs', 'reasons', 'is_estimate',
    'schedule_mode', 'start_day', 'end_day', 'risk_adjusted_utility_yuan'];
  const rows = [headers.join(',')];
  for (const r of result.candidates) {
    rows.push([
      r.id, r.site, r.group, r.title || r.id, r.status, r.selected ? 'true' : 'false',
      r.upfront_yuan == null ? '' : r.upfront_yuan.toFixed(2),
      r.net_yuan == null ? '' : r.net_yuan.toFixed(2),
      r.staff ?? '', r.lead_days ?? '', r.risk_hours ?? '', r.payback_runs ?? '',
      (r.reasons || []).join(';'), 'true',
      result.policy.schedule_mode, r.start_day, r.end_day, r.risk_adjusted_utility_yuan?.toFixed(2),
    ].map(csvCell).join(','));
  }
  const stamp = result.date_utc || 'custom';
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\ufeff' + rows.join('\r\n')], {type: 'text/csv;charset=utf-8'}));
  link.download = `EnergyTrace-portfolio-${result.source}-${stamp}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}

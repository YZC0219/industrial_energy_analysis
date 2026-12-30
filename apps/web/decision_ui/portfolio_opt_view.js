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

function shortMoney(v) {
  if (v >= 10000) return (v / 10000).toFixed(v % 10000 === 0 ? 0 : 1) + t('万', '0k');
  return String(Number(v.toFixed(2)));
}

function frontierSvg(points) {
  if (!points || points.length < 2) return '';
  const w = 560, h = 186, left = 64, right = 540, top = 18, floor = 148;
  const maxX = Math.max(...points.map(p => p.budget_yuan), 1);
  const maxY = Math.max(...points.map(p => p.total_net_yuan), 1);
  const x = v => +(left + (right - left) * (v / maxX)).toFixed(2);
  const y = v => +(floor - (floor - top) * (v / maxY)).toFixed(2);
  const grid = [0, 0.25, 0.5, 0.75, 1].map(f => {
    const yy = y(maxY * f);
    return `<line x1="${left}" x2="${right}" y1="${yy}" y2="${yy}" stroke="var(--rule)"/>
      <text x="${left - 8}" y="${yy + 4}" text-anchor="end" fill="var(--sub)" font-size="11">${esc(shortMoney(maxY * f))}</text>`;
  }).join('');
  const path = points.map((p, i) => `${i ? 'L' : 'M'}${x(p.budget_yuan)},${y(p.total_net_yuan)}`).join(' ');
  const area = `${path} L${x(points[points.length - 1].budget_yuan)},${floor} L${x(points[0].budget_yuan)},${floor} Z`;
  const dots = points.map(p => {
    const cx = x(p.budget_yuan), cy = y(p.total_net_yuan);
    const guide = p.is_current
      ? `<line x1="${cx}" x2="${cx}" y1="${top}" y2="${floor}" stroke="var(--primary)" stroke-dasharray="4 3"/>`
      : '';
    const r = p.is_current ? 5.5 : 3.5;
    const fill = p.is_current ? 'var(--primary)' : 'var(--surface)';
    return `${guide}<circle cx="${cx}" cy="${cy}" r="${r}" fill="${fill}" stroke="var(--primary)" stroke-width="2"/>`;
  }).join('');
  const xLabels = points.filter((_, i) => i === 0 || i === points.length - 1 || i % 2 === 0).map(p =>
    `<text x="${x(p.budget_yuan)}" y="${h - 14}" text-anchor="middle" fill="var(--sub)" font-size="11">${esc(shortMoney(p.budget_yuan))}</text>`
  ).join('');
  const label = t('预算-净收益有效前沿（横轴：预算元，纵轴：预计净收益元）',
    'Budget vs. projected net savings frontier (X: budget CNY, Y: projected net CNY)');
  return `<div class="op-frontier-wrap">
    <svg id="opOptFrontierSvg" role="img" aria-label="${esc(label)}" viewBox="0 0 ${w} ${h}" width="100%">
      ${grid}
      <path d="${area}" fill="var(--primary)" fill-opacity="0.10"/>
      <path d="${path}" fill="none" stroke="var(--primary)" stroke-width="2.4" stroke-linejoin="round"/>
      ${dots}${xLabels}
    </svg>
    <div class="op-frontier-pills" role="group" aria-label="${t('点击切换预算档位', 'Jump to budget tier')}">
      ${points.filter(p => p.budget_yuan > 0).map(p => `<button type="button" data-frontier-budget="${esc(String(p.budget_yuan))}" class="${p.is_current ? 'primary' : 'secondary'}">
        ${esc(shortMoney(p.budget_yuan))} → ${esc(money(p.total_net_yuan))} (${p.selected_count})</button>`).join('')}
    </div>
  </div>`;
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
    <div class="table-wrap"><table id="opOptProjectList">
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
  const rows = result.selected.map(r => {
    const action = isOpsd
      ? `<td><a class="op-jump" href="/decisions?source=opsd&site=${encodeURIComponent(r.site)}&date=${encodeURIComponent(result.date_utc)}&mode=${encodeURIComponent(result.mode)}&view=shift&priority=1">${t('查看逐时与分派 ↗', 'Inspect & assign ↗')}</a></td>`
      : '';
    return `<tr>
      <td>${esc(fmtSite(r.site))}</td><td>${esc(fmtTitle(r))}</td>
      <td>${esc(money(r.upfront_yuan))}</td><td>${esc(money(r.net_yuan))}</td>
      <td>${r.staff}</td><td>${r.lead_days}d</td><td>${r.risk_hours}h</td>
      <td>${r.payback_runs == null ? '—' : r.payback_runs}</td>${action}
    </tr>`;
  }).join('');
  return `<div class="table-wrap"><table id="opOptSelected">
    <thead><tr>
      <th>${t('工厂', 'Site')}</th><th>${t('方案', 'Plan')}</th><th>${t('一次投入', 'Upfront')}</th>
      <th>${t('预计净收益', 'Net')}</th><th>${t('人员', 'Staff')}</th><th>${t('周期', 'Lead')}</th>
      <th>${t('风险', 'Risk')}</th><th>${t('回本次数', 'Payback')}</th>
      ${isOpsd ? `<th>${t('执行联动', 'Action')}</th>` : ''}
    </tr></thead>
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

function executionSection(exec) {
  if (!exec) return '';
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
    const href = exec.date_utc
      ? `?source=opsd&site=${encodeURIComponent(it.site)}&date=${encodeURIComponent(exec.date_utc)}&mode=${encodeURIComponent(mode)}&view=shift`
      : '';
    return `<li class="op-exec-row" data-exec-site="${esc(it.site)}" data-exec-stage="${esc(it.tracking_stage)}">
      <span><strong>${esc(fmtSite(it.site))}</strong> · ${esc(t(it.title, it.title_en || it.title))}</span>
      <span class="op-exec-meta">
        <span class="op-state" data-state="${esc(it.tracking_stage)}">${esc(stageText)}</span>
        ${it.owner ? `<span>${esc(it.owner)}</span>` : ''}
        ${it.window_days ? `<span>${it.window_days}d</span>` : ''}
        ${href ? `<a class="op-jump" href="${href}">${t('查看站点任务 ↗', 'Site tasks ↗')}</a>` : ''}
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
  const canWrite = proposalsState?.can_write !== false;
  const subject = proposalsState?.subject || '';
  const defaultTitle = result.source === 'custom'
    ? t('多厂节能组合立项', 'Multi-plant portfolio proposal')
    : t(`${result.date_utc} 三厂组合立项`, `${result.date_utc} 3-site portfolio`);

  const submitForm = canWrite && result.summary.selected_count > 0 ? `<details id="opOptProposeBox">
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
    return `<div class="op-prop-card" data-proposal="${esc(item.id)}" data-status="${esc(item.status)}">
      <div class="op-intro">
        <strong>${esc(item.title)}</strong>
        <span class="op-state" data-state="${esc(item.status)}">${esc(propStatusLabels[item.status] ? propStatusLabels[item.status]() : item.status)} · v${item.revision}</span>
      </div>
      <p class="op-hint">${esc(item.actor)} · ${t(`入选 ${item.selected_count} 项`, `${item.selected_count} selected`)} ·
        ${t('投入 ', 'Upfront ')}${esc(money(item.total_upfront_yuan))} · ${t('预计净收益 ', 'Net ')}${esc(money(item.total_net_yuan))} ·
        ${t('人员 ', 'Staff ')}${item.total_staff} · <span class="op-token">${esc(item.portfolio_token.slice(0, 10))}</span></p>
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
      <label>${t('单方案最大复核风险（小时）', 'Max risk per plan (h)')}<input type="number" name="max_risk_hours" min="0" max="${isCustom ? 10000 : 96}" step="1" value="${esc(String(p.max_risk_hours))}" required></label>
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
  ${isCustom ? customEditor(customProjects) : ''}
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
      'Decision support only (no device control). Projected estimates are kept separate from verified actuals.')}
      ${result.portfolio_token ? `<span id="opOptToken" class="op-token">${t('快照指纹 ', 'Snapshot ')}${esc(result.portfolio_token.slice(0, 12))}</span>` : ''}</p>
    <div class="op-intro"><strong>${t('推荐入选方案组合', 'Recommended portfolio')}</strong>
      <span class="op-export-btns">
        <button type="button" id="opOptExportCsv" class="secondary">${t('导出方案 CSV ↓', 'Export CSV ↓')}</button>
        <button type="button" id="opOptExportJson" class="secondary">${t('导出审批快照 JSON ↓', 'Approval JSON ↓')}</button>
      </span></div>
    ${selectedRowsCount(result)}
    ${result.frontier && result.frontier.length > 1 ? `<div class="op-intro"><strong>${t('预算敏感性与有效前沿', 'Budget sensitivity frontier')}</strong>
      <span>${t('点击预算档位快速重算', 'Click any budget tier to recalculate')}</span></div>${frontierSvg(result.frontier)}` : ''}
    <details id="opOptAll"><summary>${t('查看全部候选方案与筛除原因', 'Inspect all candidates and exclusion reasons')} · ${s.candidate_count}</summary>
      ${table(
        [t('工厂', 'Site'), t('方案', 'Plan'), t('状态', 'Status'), t('投入', 'Upfront'),
         t('预计净收益', 'Net'), t('人员', 'Staff'), t('周期', 'Lead'), t('风险', 'Risk'), t('说明', 'Reason')],
        allRows,
        'opOptCandidates'
      )}
    </details>
    ${approvalSection(result, proposalsState, executionMap)}
  </section>`;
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
  const snapshot = {
    version: result.version,
    portfolio_token: result.portfolio_token,
    source: result.source,
    date_utc: result.date_utc ?? null,
    mode: result.mode ?? null,
    assumption_source: result.assumption_source,
    device_control: false,
    is_estimate: true,
    note: result.note,
    note_en: result.note_en,
    policy: result.policy,
    summary: result.summary,
    selected: result.selected,
    frontier: result.frontier,
    candidates: result.candidates,
  };
  const stamp = result.date_utc || 'custom';
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(snapshot, null, 2)], {type: 'application/json;charset=utf-8'}));
  link.download = `EnergyTrace-portfolio-snapshot-${result.source}-${stamp}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}

export function exportPortfolioCsv(result) {
  const headers = ['id', 'site', 'group', 'title', 'status', 'selected', 'upfront_yuan', 'net_yuan',
    'staff', 'lead_days', 'risk_hours', 'payback_runs', 'reasons', 'is_estimate'];
  const rows = [headers.join(',')];
  for (const r of result.candidates) {
    rows.push([
      r.id, r.site, r.group, r.title || r.id, r.status, r.selected ? 'true' : 'false',
      r.upfront_yuan == null ? '' : r.upfront_yuan.toFixed(2),
      r.net_yuan == null ? '' : r.net_yuan.toFixed(2),
      r.staff ?? '', r.lead_days ?? '', r.risk_hours ?? '', r.payback_runs ?? '',
      (r.reasons || []).join(';'), 'true',
    ].map(csvCell).join(','));
  }
  const stamp = result.date_utc || 'custom';
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\ufeff' + rows.join('\r\n')], {type: 'text/csv;charset=utf-8'}));
  link.download = `EnergyTrace-portfolio-${result.source}-${stamp}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}

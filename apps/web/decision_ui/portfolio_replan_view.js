// The server owns the approval, evidence eligibility and optimization result.
import {t} from './locale.js';
import {esc} from './evidence.js';
import {money} from './window_view.js';
import {daySpan, planTitle} from './portfolio_plan_view.js';

const people = n => t(`${n} 人`, n === 1 ? '1 person' : `${n} people`);
const days = n => t(`${n} 天`, n === 1 ? '1 day' : `${n} days`);
const onDay = n => t(`第 ${n} 天`, `Day ${n}`);
const dateLabel = window => window.deferred ? t('暂缓','On hold') : daySpan(window);
const signed = n => (n > 0 ? '+' : '') + money(n);
const stageNames = {
  assigned:t('待开工','Pending'), in_progress:t('在建','In progress'), implemented:t('已实施','Implemented'),
  cancelled:t('已取消','Cancelled'), reviewed:t('已核验','Reviewed')
};
const why = {
  late_start:t('原定开工日已过','Past scheduled start'),
  staff_shortage:t('可用人员减少','Fewer people available'),
  low_return:t('收益低于立项预期','Return below approval'),
  nonpositive:t('扣除成本和风险后收益不为正','No positive return after cost and risk'),
  payback:t('超过回收期上限','Payback limit exceeded'),
  window:t('剩余工期不足','Too few days left'),
  not_ready:t('场地尚未就绪，暂不能执行即时项目','Site unavailable for an immediate milestone'),
  capacity:t('无法凑齐施工人员','Insufficient crew'),
  shared_capacity:t('优先安排了组合收益更高的项目','Other projects give a higher total return'),
  resumed:t('恢复排期','Rescheduled from hold'),
  crew_shift:t('错开施工人员占用时段','Staggered to share the crew'),
  running_locked:t('保留在建人员','Crew reserved'),
  closed:t('不参与重排','Excluded from replanning'),
  running_capacity:t('在建项目已经超过可用人数。请核对人手。','Work in progress already exceeds available staff. Check crew size.'),
  running_window:t('在建项目会超过原审批工期。请先复核剩余天数。','Ongoing work extends beyond the deadline. Check remaining days.'),
  nothing_pending:t('没有待开工的项目。','No projects awaiting a start.'),
  unchanged:t('当前安排仍然可行，无需重复保存。','The current schedule still fits. No change to save.')
};

function basis(r, i, c) {
  const ref = Object.hasOwn(c.references,r.id) ? c.references[r.id] : null;
  const manual = ref?.reported_net_yuan != null;
  const options = r.reference_options;
  const missing = ref?.field_task_id && !options.some(o=>o.field_task_id === ref.field_task_id);
  const low = options.filter(o => o.difference_per_run_yuan < 0);
  const choice = options.map(o => `<option value="${esc(o.field_task_id)}" ${ref?.field_task_id === o.field_task_id ? 'selected' : ''}>
    ${esc(o.last_day)} · ${money(o.average_day_yuan)}${t('/天','/day')} · ${esc(o.field_task_id.slice(0,6))}</option>`).join('');
  return `<div class="rp-basis" data-basis="${i}">
    <label>${esc(planTitle(r))}
      <select data-source>
        ${missing ? `<option value="unavailable" selected disabled>${t('原核验记录不可用','Review unavailable')}</option>` : ''}
        <option value="">${t('按立项预计','Approved estimate')} · ${money(r.net_yuan)}</option>
        ${choice}
        <option value="manual" ${manual ? 'selected' : ''}>${t('外部填报 · 仅试算','Reported · estimate only')}</option>
      </select>
    </label>
    ${low.length ? `<p class="rp-warning">${t(`${low.length} 条同方案核验低于预期`,`${low.length} below-target field reviews`)} ·
      ${t('预计每次','Expected per run')} ${money(r.saving_yuan)}</p>` : ''}
    <div data-manual ${manual ? '' : 'hidden'}>
      <label>${t('同周期净收益（元）','Net for the same period (CNY)')}
        <input type="number" step=".01" min="-1000000000" max="1000000000" data-net required value="${esc(ref?.reported_net_yuan)}">
      </label>
      <label>${t('数据来源','Source')}
        <input data-origin required maxlength="1200" value="${esc(ref?.source)}" placeholder="${t('如工厂复核单号','e.g. site review ID')}">
      </label>
    </div>
    <p class="op-hint" data-reference></p>
  </div>`;
}

export function referenceHint(row, value) {
  if (!value) return '';
  if (value === 'unavailable') return t('原记录已不符合引用条件，请重新选择收益依据。',
    'The saved review is no longer eligible. Choose a basis before previewing.');
  if (value === 'manual') return t('填入扣除投入及执行成本后的净额。','Include upfront and execution costs.');
  const f = row.reference_options.find(o=>o.field_task_id===value);
  if (!f) return '';
  return `${f.first_day} – ${f.last_day} · ${t('已核验合计','Verified total')} ${money(f.observed_total_yuan)}.
    ${t('每个核验日折作一次执行，按日均收益重估。','Treat each observed day as one run and use the daily average.')}`;
}

function inputs(frame, waiting, running) {
  const {policy:p, conditions:c} = frame;
  const sites = [...new Set(waiting.map(r=>r.site))];
  const count = waiting.reduce((n,r)=>n+r.reference_options.length,0);
  const low = waiting.some(r=>r.reference_options.some(o=>o.difference_per_run_yuan<0));
  const last = Math.max(1,p.max_lead_days);
  return `<form id="rpControls">
    <h3>${t('执行条件','Execution inputs')}</h3>
    <div class="rp-grid">
      <label>${t('当前第几天','Current day')}
        <input name="as_of_day" type="number" required min="${c.as_of_day}" max="${last}" value="${c.as_of_day}">
      </label>
      <label>${t('可用人数','Available staff')}
        <input name="staff_limit" type="number" required min="0" max="${p.staff_limit}" value="${c.staff_limit}">
      </label>
    </div>
    <label id="rpRestore">${t('恢复满员日（可选）','Full crew from day (optional)')}
      <input name="restore_day" type="number" min="${c.as_of_day+1}" max="${last}" value="${esc(c.restore_day)}"
        placeholder="${t('留空则维持当前人数','Blank keeps the reduced crew')}">
    </label>
    ${running.length ? `<fieldset><legend>${t('在建项目还需几天','Days left on ongoing work')}</legend>
      <p class="op-hint">${t('核对剩余天数，含今天。人手优先留给在建项目。','Confirm days including today. Ongoing work keeps its crew.')}</p>
      ${running.map(r=>`<label>${esc(planTitle(r))} · ${people(r.staff)}
        <input data-remaining="${esc(r.id)}" type="number" min="1" max="3650" value="${c.remaining_days[r.id]}" required>
      </label>`).join('')}</fieldset>` : ''}
    <fieldset><legend>${t('各厂最早开工日','Earliest start by site')}</legend>
      <div class="rp-grid">${sites.map(site=>`<label>${esc(site)}
        <input type="number" data-ready="${esc(site)}" min="1" max="3650" value="${esc(Object.hasOwn(c.ready_days,site) ? c.ready_days[site] : null)}"
          placeholder="${t('当前日','Today')}">
      </label>`).join('')}</div>
    </fieldset>
    <details id="rpEvidence" ${low || Object.keys(c.references).length ? 'open' : ''}>
      <summary>${t('收益偏差','Return variance')} · ${t(`${count} 条核验可参考`,`${count} field references`)}</summary>
      <p class="op-hint">${t('仅同厂同方案的可比核验可引用。填报只影响试算，预计净收益不超过原审批值。',
        'Use comparable field reviews for the same site and plan. Reports affect estimates only. Gains are capped at approval.')}</p>
      ${waiting.map(r=>basis(r,frame.items.indexOf(r),c)).join('')}
    </details>
    <button type="submit" class="primary" id="rpPreview">${t('预览重排结果','Preview new schedule')}</button>
    <p class="rp-foot">${t('仅调整待开工项目。审批工期、预算和风险上限保持不变。','Only pending projects move. Approved time, budget and risk limits stay fixed.')}</p>
  </form>`;
}

function evidence(row) {
  const e = row.evidence;
  if (!e) return '';
  const source = e.kind === 'verified_field' ?
    `${t('现场核验','Field review')} № ${esc(e.field_task_id.slice(0,8))} · ${days(e.observed_days)}
     · ${t('预计每次','Per run')} ${money(e.approved_per_run_yuan)} → ${t('实测日均','Observed/day')} ${money(e.average_day_yuan)}
     · ${t(`按 ${e.runs} 次估算`,`${e.runs} runs projected`)}`
    : `${t('外部填报','Reported')} · ${esc(e.source)}`;
  return `<p class="rp-note">${source} · ${t('相对立项净额','vs. approval')} ${signed(e.net_difference_yuan)}
    ${e.payback_runs != null ? ` · ${t(`回收期 ${e.payback_runs} 次`,`Payback in ${e.payback_runs} runs`)}` : ''}</p>`;
}

function band(w, horizon, label, kind, showMoney=true) {
  const x = 100 * (w.start_day-1) / horizon;
  const length = 100 * (w.end_day-w.start_day+1) / horizon;
  return `<div class="rp-band" data-kind="${kind}"><span>${label}</span>
    <svg aria-hidden="true">${w.start_day ? `<rect x="${x}%" width="${length}%" height="100%" rx="2"/>` : ''}</svg>
    <span>${esc(dateLabel(w))}</span><b>${showMoney && !w.deferred ? money(w.net_yuan) : '—'}</b></div>`;
}

function line(r, c, horizon, hasResult) {
  const waiting = r.stage === 'assigned', w = hasResult ? r.after : r.before;
  const hold = waiting && w.deferred;
  const reasons = (hasResult || r.reservation) ? r.reasons.map(code=>{
    if (code === 'site_delay') return t(`工厂最早第 ${c.ready_days[r.site]} 天开工`,`Site ready on day ${c.ready_days[r.site]}`);
    if (code === 'late_start') return t(`已晚开工 ${days(r.late_days)}`,`${days(r.late_days)} late`);
    return why[code];
  }) : [];
  if (r.overrun_days) reasons.push(t(`预计晚完工 ${days(r.overrun_days)}`,`Finish delayed by ${days(r.overrun_days)}`));
  if (hold && w.net_yuan != null) reasons.push(t(`暂缓项目预计净额 ${money(w.net_yuan)}`,`Net estimate on hold ${money(w.net_yuan)}`));
  return `<li data-item="${esc(r.id)}">
    <div class="rp-label"><strong>${esc(planTitle(r))}</strong>
      <span>${esc(r.site)} · ${people(r.staff)}</span>
      <b class="${hold ? 'rp-warning' : ''}">${hold ? t('暂缓','On hold') : stageNames[r.stage]}</b></div>
    ${waiting ? `${band(r.before,horizon,hasResult ? t('调整前','Before') : t('当前','Current'),'before')}
      ${hasResult ? band(r.after,horizon,t('调整后','After'),'after') : ''}`
      : r.reservation && r.reservation.end_day <= horizon ? band(r.reservation,horizon,t('占用','Booked'),'fixed',false) : ''}
    <p class="rp-note">${t('立项','Approved')} ${esc(dateLabel(r.approved))} · ${money(r.net_yuan)}
      ${reasons.length ? ' · '+reasons.join(' · ') : ''}</p>
    ${evidence(r)}
  </li>`;
}

function variance(plan) {
  const d = plan.deviations, parts = [];
  if (d.peak_shortage) parts.push(t(`第 ${d.first_shortage_day} 天起，共 ${d.shortage_days} 天缺人，最多缺 ${d.peak_shortage} 人`,
    `Short-staffed on ${days(d.shortage_days)} from day ${d.first_shortage_day}. Peak gap ${people(d.peak_shortage)}`));
  if (d.late_count) parts.push(t(`${d.late_count} 项已过开工日`,`${d.late_count} past start date`));
  if (d.overrun_count) parts.push(t(`${d.overrun_count} 项在建预计延期`,`${d.overrun_count} ongoing with delays`));
  if (d.below_target_count) parts.push(t(`${d.below_target_count} 项收益低于立项预期`,`${d.below_target_count} below expected return`));
  return parts.length ? `<p class="rp-variance">${parts.join(' · ')}</p>` : '';
}

function comparison(plan) {
  const {before:a,after:b,delta:d,conditions:c} = plan;
  if (!b) return `${variance(plan)}<p class="rp-alert">${plan.reasons.map(code=>why[code]).filter(Boolean).join(' ')}</p>`;
  const cells = [
    [t('待开工预计净收益','Pending net estimate'),money(a.net_yuan),money(b.net_yuan),signed(d.net_yuan)],
    [t('排入项目','Scheduled'),a.selected_count,b.selected_count,
      t(`暂缓 ${plan.remaining_count-b.selected_count} 项`,`${plan.remaining_count-b.selected_count} on hold`)],
    [t('峰值用工','Peak staff'),people(a.peak_staff),people(b.peak_staff),
      t(`共 ${b.staff_days} 人天`,`${b.staff_days} person-days`)],
    [t('完工日','Finish'),a.completion_days ? onDay(a.completion_days) : '—',
      b.completion_days ? onDay(b.completion_days) : '—',t('含在建','Incl. ongoing')]
  ];
  const conditions = [
    onDay(c.as_of_day), t(`可用 ${people(c.staff_limit)}`,`${people(c.staff_limit)} available`),
    c.restore_day ? t(`第 ${c.restore_day} 天满员`,`Full crew from day ${c.restore_day}`) : '',
    ...plan.reasons.filter(k=>k === 'unchanged').map(code=>why[code])
  ];
  return `<div class="rp-totals">
    ${cells.map(([key,x,y,z])=>`<div><span>${key}</span><strong>${y}</strong><span>${t('原','Was')} ${x} · ${z}</span></div>`).join('')}
  </div>
  ${variance(plan)}
  <p class="rp-foot">${conditions.filter(Boolean).join(' · ')}</p>
  <details class="rp-audit"><summary>${t('核对分段用工与风险','Crew intervals and risk')}</summary>
    <p>${t('风险调整后收益','Risk-adjusted return')} ${money(a.risk_adjusted_utility_yuan)} → ${money(b.risk_adjusted_utility_yuan)}
    · ${t('风险时长','Risk hours')} ${a.risk_hours} → ${b.risk_hours}
    · ${t('待投入','Upfront')} ${money(a.upfront_yuan)} → ${money(b.upfront_yuan)}</p>
    ${plan.schedule.map(p=>`<p>${daySpan(p)} · ${people(p.staff)} · ${p.project_ids.map(esc).join(' / ')}</p>`).join('')}
  </details>`;
}

function result(frame, plan) {
  return `${plan ? comparison(plan) : ''}
    <ul class="rp-lines">${(plan || frame).items.map(r=>line(r, (plan || frame).conditions,
      Math.max(1,frame.policy.max_lead_days), Boolean(plan?.after))).join('')}</ul>`;
}

export function previewView(frame, plan) {
  const canSave = plan.can_apply && frame.can_write;
  return `<h3>${t('调整前后对比','Before and after')}</h3>${result(frame, plan)}
    ${!frame.can_write ? `<p class="op-hint">${t('当前账号可预览，保存需要写入权限。','Your role allows previews only.')}</p>` : ''}
    ${canSave ? `<form id="rpConfirm">
      <label>${t('调整人','Planner')}
        <input required maxlength="64" name="actor" value="${esc(frame.subject)}" ${frame.subject ? 'readonly' : ''}>
      </label>
      <label>${t('调整原因','Reason for change')}
        <input required name="note" maxlength="1200" placeholder="${t('如一厂检修延期，施工人员先去三厂','e.g. Site 1 delayed, move crew to Site 3')}">
      </label>
      <button class="primary" id="rpApply" type="submit">${t('确认应用排期','Apply schedule')}</button>
      <p class="rp-foot">${t('保留原审批和任务编号。暂缓的任务需要重新排入后才能开工。',
        'Approval and task IDs stay intact. Held tasks must be scheduled before starting.')}</p>
    </form>` : ''}`;
}

export function historyView(frame, index) {
  const record = frame.history[index];
  return `<p>${esc(record.note)}</p>${result(frame,record.plan)}`;
}

export function currentView(frame) {
  return `<h3>${t('当前执行排期','Current schedule')}</h3>${result(frame,null)}
    <p class="rp-foot">${t('条形表示项目在审批工期中的位置。第 1 天为立项计划起点，和历史电表日期分开。','Bars use the approved project calendar. Day 1 is the planned start, independent of historical meter dates.')}</p>`;
}

export function editor(frame, saved) {
  const waiting = frame.items.filter(r=>r.stage === 'assigned');
  const running = frame.items.filter(r=>r.stage === 'in_progress');
  const p = frame.policy;
  return `<div id="opReplan">
    <div class="rp-heading">
      <div><h3>${esc(frame.title)} <small>v${frame.revision}</small></h3>
        <p>${t('审批上限','Approved limits')} · ${days(p.max_lead_days)} · ${people(p.staff_limit)} · ${money(p.budget_yuan)}
        · ${t(`待开工 ${waiting.length} 项，在建 ${running.length} 项`,`${waiting.length} pending, ${running.length} ongoing`)}</p></div>
      <button class="secondary" type="button" id="rpRefresh">${t('刷新进度','Reload progress')}</button>
    </div>
    <div role="status" id="rpStatus" tabindex="-1">${saved ? t(`排期已更新为 v${saved}，原审批保留在台账中。`,`Schedule v${saved} saved. Original approval retained.`) : ''}</div>
    <div id="rpLayout" class="${waiting.length ? '' : 'rp-only'}">
      ${waiting.length ? inputs(frame,waiting,running) : `<p>${why.nothing_pending}</p>`}
      <section id="rpResult" tabindex="-1" aria-label="${t('执行排期','Execution schedule')}">${currentView(frame)}</section>
    </div>
    <div class="rp-history"><h3>${t('调整记录','Schedule history')} · ${frame.history.length}</h3>
      ${frame.history.map((h,i)=>`<details data-history="${i}"><summary>
        <b>v${h.revision}</b> · ${esc(h.actor)} · ${esc(h.recorded_at.slice(0,16).replace('T',' '))} UTC
      </summary><div></div></details>`).reverse().join('')}
    </div>
    <p class="rp-foot">${t('所有重排收益都是估算，未计入实测。工作台不会向设备发送指令。',
      'Replanning changes estimates only. No measured gains or device commands are recorded.')}</p>
  </div>`;
}

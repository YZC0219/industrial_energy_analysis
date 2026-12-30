// Only presentation lives here. Prices, credit decisions and comparisons come from the ledger.
import {t, hh} from './locale.js';
import {horizon} from './period_view.js';
import {daySpan} from './portfolio_plan_view.js';
import {priorityRecord} from './priority_view.js';
import {comparisonPeriod, evidence, modelDetails, money, quantity, range} from './window_view.js';
import {esc, num} from './evidence.js';

const status = {
  assigned:t('待执行','Assigned'), in_progress:t('执行中','In progress'),
  implemented:t('待核验','Awaiting review'), reviewed:t('已核验','Reviewed'),
  cancelled:t('已取消','Cancelled')
};
const events = {
  replan:t('调整排期','Rescheduled'),
  assign:t('分派','Assigned'), start:t('开始执行','Started'), log:t('执行记录','Progress'),
  implement:t('完成执行','Implemented'), review:t('效果核验','Reviewed'), cancel:t('取消任务','Cancelled')
};
const kind = field => field ? t('现场核验','Field review') : t('历史演练','Rehearsal');
const kwh = v => quantity(v)+' kWh';
const direction = v => v < 0 ? t('多购','Extra imports') : v > 0 ? t('少购','Avoided') : t('购电量不变','No change');
const observed = v => v === 0 ? direction(v) : `${direction(v)} ${kwh(Math.abs(v))}`;
const checks = p => p.review_count == null ?
  t('当日实测缺失或有插补，请核对现场设备和功率限制。','Readings are missing or estimated. Check equipment and power limits.') :
  p.review_count ? t(`按当日实测复核，${p.review_count} 个小时需要调整。执行前请核对设备和功率限制。`,
    `${p.review_count} hours need revision against historical readings. Check equipment and power limits before implementation.`) : '';
const state = item => `<span class="op-state" data-state="${item.status}">${status[item.status]}</span>`;
const windowName = w => w.deferred ? t('暂缓','On hold') : esc(daySpan(w));
const track = item => kind(item.kind === 'field')+' · '+horizon(item.window_days || 1)
  + (item.execution_plan && item.status === 'assigned' ? ' · '+windowName(item.execution_plan) : '');
const actual = item => {
  if (item.kind === 'replay') return t('演练不计收益','Rehearsal only');
  if (item.status === 'cancelled') return t('已取消','Cancelled');
  if (item.comparable === false) return t('工况不可比','Not comparable');
  return item.actual_saving_yuan == null ? t('待核验','Unverified') : money(item.actual_saving_yuan);
};

export function taskList(items, canWrite) {
  const count = items.filter(x => !['reviewed','cancelled'].includes(x.status)).length;
  return `<div class="op-intro"><strong>${t(`${items.length} 项任务，${count} 项待处理`,`${items.length} tasks · ${count} open`)}</strong>
    <span>${canWrite?t('本地台账','Local records'):t('只读','Read only')}</span></div>
    <div class="op-nav-row">
      <button type="button" id="opPortfolio" class="secondary">${t('跨厂收益汇总','Savings across sites')} →</button>
      <button type="button" id="opPortfolioOpt" class="secondary">${t('跨厂投资组合优化','Portfolio optimizer')} →</button>
    </div>
    ${items.length ? `<label class="op-filter">${t('状态','Status')}
      <select id="opFilter"><option value="">${t('全部状态','All statuses')}</option>
        ${Object.entries(status).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select></label>
      <div class="op-list">${items.map(item=>`
        <button type="button" data-task="${esc(item.id)}" data-status="${item.status}">
          <span class="op-intro">${state(item)} ${track(item)} · ${item.window_days>1?t('基准期截至','Baseline end'):t('基准日','Baseline')} ${esc(item.baseline_date)} UTC</span>
          <b>${esc(item.action)}</b>
          <span>${esc(item.owner)} · ${t('截止','Due')} ${esc(item.due_date)}</span>
          <span>${t('预计收益','Expected')} ${money(item.expected_saving_yuan)}　${t('实际收益','Actual')} ${actual(item)}</span>
        </button>`).join('')}</div>
        <p id="opNoMatch" hidden>${t('该状态下暂无任务。','No matching tasks.')}</p>` :
      `<div class="op-empty"><h3>${t('这块电表还没有整改记录','No tasks for this meter yet')}</h3>
        <p>${canWrite?t('在「移峰节电」中选一天，核对方案后点击「分派整改任务」。','Choose a day under Load shifting, check the plan and select Assign task.'):
        t('有写入权限的成员可从移峰方案分派任务。','A plant administrator can assign a shift plan.')}</p></div>`}`;
}

const actor = subject => `<label>${t('记录人','Recorded by')}
  <input name="actor" maxlength="64" required ${subject ? `readonly value="${esc(subject)}"` : ''}></label>`;

function planSummary(p) {
  return `<div class="op-plan">
    <div>${esc(p.date_utc)} UTC · ${p.limits.flex_pct}%${p.limits.reserve?t(' 留余量',' buffered'):''} ·
      <span>${t('移峰','Shift')} ${kwh(p.shifted_kwh)}</span> · <span>${t('预计少购','Avoid')} ${kwh(p.saved_kwh)}</span></div>
    <strong>${t('预计收益','Expected')} ${money(p.saving_yuan)}</strong>
  </div>${checks(p)?`<p class="op-warning">${checks(p)}</p>`:''}`;
}

export function assignForm(plan, subject) {
  const info = plan.replay;
  return `${planSummary(plan)}${priorityRecord(plan.prioritySnapshot)}
    <form id="opNew">
      <div class="op-pair">
        <label>${t('任务类型','Type')}<select name="kind">
          <option value="replay" ${info?'':'disabled'}>${kind(false)}</option>
          <option value="field" ${info?'':'selected'}>${kind(true)}</option>
        </select></label>
        <label>${t('完成期限','Due date')}<input type="date" name="due_date" required></label>
      </div>
      <label>${t('核验周期','Review period')}<select name="window_days">
        ${[1,7,14,28].map(n=>`<option value="${n}" ${n===(plan.window_days||1)?'selected':''}>${horizon(n)}
          · ${n===1?t('同星期对比','Same weekday'):t('工况校正','Condition adjustment')}</option>`).join('')}
      </select></label>
      <p id="opPeriodHint" class="op-hint" hidden></p>
      <p id="opReplayHint" class="op-hint">${t(`用 ${esc(info?.prior)} 和 ${esc(plan.date_utc)} 的历史电表读数演练。执行日期为模拟值，不计实际收益。`,
        `Compare ${esc(info?.prior)} and ${esc(plan.date_utc)} in the archive. Implementation is simulated. No savings will be credited.`)}</p>
      <div id="opField">
        <p class="op-hint">${t('方案来自历史试算。分派前请确认适用工况，按当前电表上传现场记录。分派后锁定基准期、方案和电价。','Check that this historical plan fits the site. Assignment locks the baseline, plan and rates for this meter.')}</p>
        ${evidence(plan.site, true)}
      </div>
      <div class="op-pair">${actor(subject)}<label>${t('负责人','Assigned to')}<input name="owner" required maxlength="64"></label></div>
      <label>${t('整改措施','Action')}<textarea rows="2" name="action" maxlength="1200" required placeholder="${t('写明设备、调整时段和操作要求','Specify equipment, timing and operating limits')}"></textarea></label>
      <label>${t('分派原因','Reason')}<input name="reason" maxlength="1200" required></label>
      <div class="op-submit"><button class="primary">${t('确认分派','Assign task')}</button></div>
    </form>`;
}

function schedule(p) {
  const lim = p.limits;
  return `<details><summary>${t('查看分派时的逐小时方案','Original hourly schedule')} · ${esc(p.date_utc)} UTC</summary>
    ${checks(p)?`<p class="op-warning">${checks(p)}</p>`:''}
    <p>${t('预测模型','Model')} ${esc(p.model)} · ${lim.flex_pct}% · ${lim.block_hours} h · ${t('上限','Cap')} ${num(p.ceiling_kw,3)} kW
      ${lim.reserve ? t(' · 留余量',' · Buffered') : ''}
      ${lim.idle_kw ? ` · ${hh(lim.idle_start)}–${hh(lim.idle_end)} UTC ${t('停机','off')} ${lim.idle_kw} kW`:''}</p>
    <p>${p.price_source==='custom'?t('自定义电价','Custom rates'):t('奥地利日前参考价','Austrian reference prices')} ·
      ${money(p.before_yuan)} → ${money(p.after_yuan)} · ${t('移峰','Shift')} ${kwh(p.shifted_kwh)}</p>
    <div class="table-wrap" tabindex="0"><table><thead><tr>
      <th>UTC</th><th>¥/kWh</th><th>${t('预测','Forecast')} kWh</th><th>${t('计划','Plan')} kWh</th>
    </tr></thead><tbody>${p.hourly_kwh.map((v,h)=>`<tr><th scope="row">${hh(h)}</th><td>${num(p.prices_yuan_per_kwh[h],4)}</td>
      <td>${num(v,6)}</td><td>${num(p.adjusted_kwh[h],6)}</td></tr>`).join('')}</tbody></table></div></details>`;
}

function timeline(item) {
  return `<details id="opLog" open><summary>${t('任务记录','Activity')} · ${item.events.length}</summary>
    <ol>${item.events.map(e=>`<li>
      <div class="op-intro"><b>${events[e.operation]} · ${esc(e.actor)}</b>
        <time datetime="${esc(e.recorded_at)}">${esc(e.recorded_at.slice(0,16).replace('T',' '))} UTC</time></div>
      <p>${esc(e.note)}</p>
      ${e.execution_plan ? `<p>${windowName(e.previous_plan)} → ${windowName(e.execution_plan)} · v${e.proposal_revision}</p>` : ''}
      ${e.implemented_on?`<p>${e.simulated?t('模拟实施日','Simulated changeover'):t('实施日','Implemented')} ${esc(e.implemented_on)}
        ${e.execution_ref?` · ${t('凭据','Reference')} ${esc(e.execution_ref)}`:''}</p>`:''}
    </li>`).join('')}</ol></details>`;
}

export function comparison(result, baseline, observation) {
  if (result.daily) return comparisonPeriod(result,baseline,observation);
  const a = result.before, b = result.after;
  const rows = [
    [t('购电量','Imports')+' (kWh)',quantity(a.kwh),quantity(b.kwh)],
    [t('最大小时均功率','Peak hourly mean')+' (kW)',quantity(a.peak_kw),quantity(b.peak_kw)],
    [t('购电费','Energy charge'),money(a.cost_yuan),money(b.cost_yuan)]
  ];
  return `<section class="op-review" aria-labelledby="opCompare">
    <h3 id="opCompare">${result.kind==='replay'?t('历史读数对比','Historical readings'):t('整改前后对比','Before and after')} · UTC</h3>
    <div class="table-wrap" tabindex="0"><table class="op-totals"><thead><tr>
      <th>${t('指标','Measure')}</th><th>${esc(a.date_utc)}</th><th>${esc(b.date_utc)}</th>
    </tr></thead><tbody>${rows.map(([name,x,y])=>`<tr><th scope="row">${name}</th><td>${x}</td><td>${y}</td></tr>`).join('')}</tbody></table></div>
    <div class="op-deltas">
      <div>${direction(result.difference_kwh)}<strong>${kwh(Math.abs(result.difference_kwh))}</strong></div>
      <div>${t('账单差额','Bill difference')}<strong>${money(result.bill_difference_yuan)}</strong></div>
      <div>${t('其中电价影响','Rate effect')}<strong>${money(result.price_effect_yuan)}</strong></div>
      <div>${t('同价电费差额','Same-rate difference')}<strong>${money(result.constant_price_difference_yuan)}</strong></div>
    </div>
    <p class="op-hint">${result.kind==='replay' ?
      t('两天使用分派时的电价。电费差额为前减后，负值表示多付费。历史演练不计实际收益。','Both days use the assigned rates. A negative bill difference means higher cost. This rehearsal earns no savings credit.') :
      t(`按整改后电价重算，整改前购电费为 ${money(result.repriced_before_yuan)}。减去整改后电费得到同价差额。负值表示多付费。`,
        `At the later rates the earlier bill is ${money(result.repriced_before_yuan)}. Subtract the later bill for the same-rate difference. A negative difference means higher cost.`)}</p>
    <div class="plot-key"><span class="ref">${esc(a.date_utc)}</span><span class="actual">${esc(b.date_utc)}</span>
      <span>${t('逐时购电量','Hourly imports')} · kWh</span></div>
    <div class="meter-plot" id="opCurve" role="slider" tabindex="0" aria-valuemin="0" aria-valuemax="23"
      aria-label="${t('前后购电对比，左右方向键查看','Compare imports with the arrow keys')}"></div>
    <p class="point-note"></p>
    <details><summary>${t('逐小时读数与来源','Hourly readings and sources')}</summary>
      <p>${esc(a.date_utc)} · ${esc(baseline.source)}<br>${esc(b.date_utc)} · ${esc(observation.source)}</p>
      <div class="table-wrap" tabindex="0"><table><thead><tr><th>UTC</th>
        <th>${t('前','Before')} kWh</th><th>${t('后','After')} kWh</th>
        <th>${t('前','Before')} ¥/kWh</th><th>${t('后','After')} ¥/kWh</th>
      </tr></thead><tbody>${baseline.hourly_kwh.map((v,h)=>`<tr><th scope="row">${hh(h)}</th>
        <td>${num(v,6)}</td><td>${num(observation.hourly_kwh[h],6)}</td>
        <td>${num(baseline.prices_yuan_per_kwh[h],4)}</td><td>${num(observation.prices_yuan_per_kwh[h],4)}</td></tr>`).join('')}
      </tbody></table></div></details>
  </section>`;
}

export function taskDetail(item, canWrite) {
  const end = item.events.at(-1);
  const open = canWrite && ['assigned','in_progress','implemented'].includes(item.status);
  const next = {assigned:['start',t('开始执行','Start task')],in_progress:['implement',t('完成执行','Mark implemented')],
    implemented:['review',t('核验效果','Review outcome')]}[item.status];
  const baseline = item.snapshot.baseline;
  const work = item.portfolio_ref;
  return `<div class="op-intro">${state(item)} ${track(item)} · ${esc(item.owner)} · ${t('截止','Due')} ${esc(item.due_date)}
      <span>№ ${esc(item.id.slice(0,8))}</span></div>
    <h3 class="op-action">${esc(item.action)}</h3>
    ${item.execution_plan ? `<p class="op-hint" id="opCurrentWindow"><strong>${t('当前排期','Current schedule')} · ${windowName(item.execution_plan)}</strong>
      ${item.status === 'assigned' && item.execution_plan.deferred ? t('请先在投资组合中恢复排期，再开工。','Restore the schedule in the portfolio before starting.') : ''}</p>` : ''}
    ${work?.start_day != null ? `<p class="op-hint" id="opWorkWindow">${t('立项排期', 'Approved schedule')} ·
      ${esc(daySpan(work))} · ${esc(work.staff)} ${t('人', work.staff === 1 ? 'person' : 'people')}</p>` : ''}
    <div class="op-benefits">
      <div>${t('预计收益 · 方案日','Expected · plan day')}
        <strong id="opExpected">${money(item.expected_saving_yuan)}</strong>
        ${esc(item.date_utc)} · ${t('预计少购','Avoided')} ${kwh(item.expected_saved_kwh)}</div>
      <div>${item.window_days>1?t('实际收益 · 多日校正','Actual · adjusted'):t('实际收益 · 同价核验','Actual · fixed rates')}
        <strong id="opActual" class="${item.actual_saving_yuan < 0?'op-loss':''}">${actual(item)}</strong>
        ${item.actual_saved_kwh == null ? (item.window_days>1?horizon(item.window_days):t('单日对比','One-day comparison')) :
          observed(item.actual_saved_kwh)}</div>
    </div>
    ${end.comparable===false?`<p class="op-hint">${t('核验人判定工况不可比，本次只保留读数。','The reviewer marked the days as non-comparable. Only the observations are recorded.')}</p>`:''}
    ${open ? `<div class="op-controls">
      ${item.execution_plan?.deferred && item.status === 'assigned' ? '' : `<button class="primary" data-operation="${next[0]}">${next[1]}</button>`}
      ${item.status==='in_progress'?`<button class="secondary" data-operation="log">${t('补充执行记录','Log progress')}</button>`:''}
      <button class="op-cancel" data-operation="cancel">${t('取消任务','Cancel task')}</button></div>` : ''}
    ${end.review ? comparison(end.review,baseline,end.observation) :
      baseline.model ? modelDetails(baseline) :
      `<p class="op-hint">${t('基准日','Baseline')} ${esc(baseline.date_utc)} UTC · ${esc(baseline.source)}</p>`}
    ${priorityRecord(item.snapshot.priority)}${schedule(item.snapshot.plan)}${timeline(item)}`;
}

export function actionForm(item, op, today, subject) {
  const field = item.kind === 'field';
  const titles = {start:t('开始执行','Start task'), implement:t('完成执行','Mark implemented'),
    log:t('补充执行记录','Log progress'), review:t('核验效果','Review outcome'), cancel:t('取消任务','Cancel task')};
  const change = item.events.at(-1).implemented_on;
  const first = item.baseline_date;
  const multi = item.window_days > 1;
  const confirm = op==='review' ? t('提交核验','Save review') : t('确认','Confirm');
  return `<h3>${titles[op]} · ${track(item)}</h3>
    <p class="op-hint">${esc(item.action)}</p>
    <form id="opEvent">
      ${op==='implement' ? field ? `<div class="op-pair">
        <label>${t('实施日','Implemented on')} · UTC<input name="implemented_on" type="date" max="${today}" required></label>
        <label>${t('执行凭据或工单号','Work order or evidence ID')}<input name="execution_ref" maxlength="1200" required></label>
      </div><p class="op-hint">${t(`实施日须晚于基准日 ${first}。`,`Choose a date after the baseline, ${first}.`)}</p>` :
        `<p class="op-hint">${t('演练将方案日前一天设为模拟实施日。','The day before the plan is the simulated implementation date.')}</p>` : ''}
      ${op==='cancel'?`<p class="op-hint">${t('取消后保留记录，可从原方案重新分派。','History is retained. You can assign the original plan again.')}</p>`:''}
      ${op==='review'?`<div id="opEvidence">
        ${field ? `<p class="op-hint">${multi ?
          t(`基准期 ${range(item.snapshot.baseline)}。请上传 ${change} 之后连续 ${item.window_days} 天的记录，生产单位用 ${esc(item.snapshot.baseline.unit)}。`,
            `Baseline ${range(item.snapshot.baseline)}. Upload ${item.window_days} days after ${change}, in ${esc(item.snapshot.baseline.unit)}.`) :
          t(`基准日为 ${first}。选择 ${change} 之后、与基准日同一星期几的完整一天。`,
          `Baseline ${first}. Choose a full day after ${change}, on the same weekday as the baseline.`)}</p>
          ${evidence(item.site, false)}`:''}
        <div class="op-submit"><button class="primary" id="opPreview">${t('预览对比','Preview comparison')}</button></div>
      </div><div id="opResult"></div>`:''}
      <fieldset id="opConfirm">
        ${op==='review' && field ? `<label>${multi ?
          t('核对设备范围、产量口径和班次后，两期是否可比？','Are the equipment, production measure and shifts comparable?') :
          t('两天的设备范围、产量和班次是否可比？','Are equipment scope, output and shifts comparable?')}
          <select name="comparable" required><option value="">${t('请选择核验结论','Choose an assessment')}</option>
            <option value="yes">${multi ? t('可比，按校正差额记录实际收益','Comparable, credit the adjusted gap') :
              t('可比，按同价差额记录实际收益','Comparable, record the same-rate difference')}</option>
            <option value="no">${t('不可比，只保留对比记录','Not comparable, retain readings only')}</option>
          </select></label>`:''}
        ${actor(subject)}
        <label>${op==='review'?t('核验依据','Review rationale'):op==='cancel'?t('取消原因','Reason for cancellation'):t('执行记录','Execution note')}
          <textarea name="note" rows="2" required maxlength="1200"></textarea></label>
        <div class="op-submit"><button class="${op==='cancel'?'secondary':'primary'}" id="opSave">${confirm}</button></div>
      </fieldset>
    </form>`;
}

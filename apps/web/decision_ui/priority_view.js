// The server supplies the cash flows, screening results, ranks and hour counts.
import {t, hh} from './locale.js';
import {esc, num} from './evidence.js';

const money = v => v==null ? '—' : (v<0?'−¥':'¥')+num(Math.abs(v));
const times = n => n==null ? '—' : t(n+' 次',n+(n===1?' run':' runs'));
const payback = row => row.payback_runs===0 ? t('无投入','No outlay') : times(row.payback_runs)+
  (row.payback_month ? t(` · 第 ${row.payback_month} 月`,` · month ${row.payback_month}`) : '');
const source = data => data.cost_source==='example' ? t('示例成本','Example costs') : t('录入成本','Entered costs');
const limits = data => {
  const p = data.policy;
  const rate = p.runs_per_month ? t(` · 每月 ${p.runs_per_month} 次`,` · ${p.runs_per_month} runs/month`) : '';
  return t(`试算 ${p.runs} 次 · 最多 ${p.max_payback_runs} 次回本 · 复核上限 ${p.max_review_hours}/96 小时`,
    `${times(p.runs)} · Payback within ${times(p.max_payback_runs)} · Review limit ${p.max_review_hours}/96 h`)+rate;
};
const reasons = {
  idle:t('停机待确认','Confirm shutdown'), risk:t('复核时数超限','Over review limit'),
  cost:t('成本待补','Missing costs'), nonpositive:t('净收益不为正','No net gain'),
  payback:t('回收太慢','Slow payback'), infeasible_limit:t('功率上限不可行','Infeasible cap'),
  idle_exceeds_load:t('可停功率高于预测','Shutdown exceeds forecast'),
  idle_exceeds_history:t('可停功率高于历史负荷','Shutdown exceeds prior load')
};
const reason = row => row.reasons.map(k=>reasons[k] || t('暂不可行','Unavailable')).join(' · ');

export function optionName(row) {
  const lim = row.limits;
  const name = (row.key==='custom' ? t('自定 ','Custom ') : '')+lim.flex_pct+'%';
  return name+(lim.reserve?t(' 留余量',' buffered'):'')+
    (lim.idle_kw?t(` + 停 ${lim.idle_kw} kW`,` + ${lim.idle_kw} kW off`):'');
}

export function selectionNote(data, row, attached) {
  const selected = row.rank ? `#${row.rank} · ${source(data)}` : reason(row);
  const note = attached ? t('分派时保存排序依据','Ranking saved on assignment') : t('仅查看','Preview');
  return `${optionName(row)} · ${selected} · ${note}`;
}

function rationale(data, best) {
  const rows = data.items;
  const larger = rows.find(r=>r.net_yuan!=null && r.net_yuan>best.net_yuan);
  if (larger?.reasons.includes('risk')) {
    const limit = data.policy.max_review_hours;
    return t(`${optionName(larger)} 预计净收益 ${money(larger.net_yuan)}，但有 ${larger.risk.hours} 小时需复核，超过了 ${limit} 小时的上限。`,
      `${optionName(larger)} could save ${money(larger.net_yuan)} net, but ${larger.risk.hours} hours need review. The limit is ${limit}.`);
  }
  if (larger) return t(`${optionName(larger)} 预计净收益更高（${money(larger.net_yuan)}），但${reason(larger)}。`,
    `${optionName(larger)} could save ${money(larger.net_yuan)} net. ${reason(larger)}.`);
  const next = rows.find(r=>r.rank===2);
  if (!next) return t('其余方案暂未满足条件。','The other options do not yet qualify.');
  if (best.net_yuan>next.net_yuan)
    return t(`其次是 ${optionName(next)}，预计净收益 ${money(next.net_yuan)}。`,
      `Next is ${optionName(next)}, with an estimated net of ${money(next.net_yuan)}.`);
  if (best.risk.hours!==next.risk.hours)
    return t('净收益相同，先看需复核小时较少的方案。','Equal net savings. Fewer review hours come first.');
  if (best.payback_runs!==next.payback_runs)
    return t('净收益和复核时数相同，先看回本快的方案。','Equal net savings and review hours. Faster payback comes first.');
  if (best.upfront_yuan!==next.upfront_yuan)
    return t('其他条件相同，先看一次投入较少的方案。','Other factors tie. Lower upfront cost comes first.');
  return t('前两项指标相同，按方案编号展示。','The top two tie on all criteria. Shown in option ID order.');
}

function lead(data) {
  const best = data.items.find(r=>r.rank===1);
  if (!best) {
    const missing = data.items.some(r=>r.status==='incomplete');
    return `<h3 id="priorityTitle">${t('暂无可优先安排的方案','No option qualifies yet')}</h3>
      <p>${missing ? t('先补齐成本，再比较各项净收益。','Enter the missing costs to compare net savings.') :
        t('请逐项检查成本、回收期和负荷限制，可保留原排程。','Check costs, payback and load limits. Keeping the current schedule is an option.')}</p>`;
  }
  return `<h3 id="priorityTitle">${t('优先评估','First to review')} · ${esc(optionName(best))}</h3>
    <p class="pr-line"><span>${t('预计净收益','Estimated net')} <strong>${money(best.net_yuan)}</strong></span>
      <span>${t('回收期','Payback')} ${payback(best)}</span>
      <span>${t('需复核','Review')} ${best.risk.hours}/96 h</span></p>
    <p>${esc(rationale(data,best))}</p>`;
}

function meter(risk, threshold) {
  const high = risk.hours>threshold;
  return `<span class="pr-risk ${high?'pr-over':''}">${risk.hours}/96
    <svg viewBox="0 0 96 8" width="80" height="8" aria-hidden="true">
      <rect y="2" width="96" height="4" rx="2" fill="var(--rule)"/>
      <rect y="2" width="${risk.hours}" height="4" rx="2" fill="currentColor"/>
      <path d="M${threshold} 0v8" stroke="var(--ink)" stroke-width="1.5"/>
    </svg></span>`;
}

function comparison(data) {
  const headings = [t('方案','Option'),t('省费 / 次','Saved / run'),t('投入 + 每次成本','Upfront + per run'),
    t('预计净收益','Est. net'),t('回收期','Payback'),t('需复核 (h)','Review (h)'),t('操作','Action')];
  const entry = row => {
    const name = esc(optionName(row));
    const button = row.rank ? t('选用','Select') : t('查看','View');
    const cell = (n,v) => `<td data-label="${headings[n]}">${v}</td>`;
    return `<tr data-option="${row.key}" class="${row.rank===1?'pr-first':''}">
      <th scope="row">${row.rank?`<b>#${row.rank}</b> `:''}${name}
        ${row.reasons.length?`<small>${esc(reason(row))}</small>`:''}</th>
      ${cell(1,money(row.saving_yuan))}
      ${cell(2,row.error?'—':money(row.upfront_yuan)+' + '+money(row.per_run_yuan))}
      ${cell(3,`<strong>${money(row.net_yuan)}</strong>`)}
      ${cell(4,payback(row))}
      ${cell(5,row.risk?meter(row.risk,data.policy.max_review_hours):'—')}
      <td>${row.error?'':`<button type="button" aria-label="${button} ${name}" data-use-option="${row.key}">${button}</button>`}</td>
    </tr>`;
  };
  return `<table class="pr-list" aria-label="${t('节能方案排序','Energy plan priorities')}">
    <thead><tr>${headings.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead>
    <tbody>${data.items.map(entry).join('')}</tbody></table>`;
}

function hours(row, dates) {
  const risk = row.risk;
  const labels = {flex:t('可调量','Flex'),idle:t('停机','Shutdown'),ceiling:t('超限','Cap')};
  const counts = Object.keys(labels).map(k=>labels[k]+' '+risk[k]).join(' · ');
  return `<details class="pr-break"><summary>${esc(optionName(row))} · ${risk.by_day.join(' / ')} h</summary>
    <p>${counts} · ${t('调整前超限','Over cap before changes')} ${risk.prior_over_cap}</p>
    ${risk.checks.map((day,i)=>{
      const text = Object.entries(labels).filter(([k])=>day[k].length)
        .map(([k,name])=>`<span>${name} · ${day[k].map(hh).join(' / ')}</span>`).join('');
      return `<div><b>${esc(dates[i])}</b><div>${text||t('无复核项','No flags')}</div></div>`;
    }).join('')}
  </details>`;
}

function evidence(data) {
  const rows = data.items.filter(r=>r.risk);
  const best = rows.find(r=>r.rank===1);
  return `<details class="pr-evidence"><summary>${t('怎么算，哪些小时需要复核？','How do costs and review hours affect the order?')}</summary>
    <p>${t('预计净收益 =（单次省费 − 每次执行成本）× 执行次数 − 一次投入。回收期按单次结余回本所需的完整执行次数向上取整。单次结余不为正时无法回本。',
      'Estimated net = (bill savings − operating cost per run) × runs − upfront cost. Payback rounds up to whole runs. A non-positive margin cannot recover the outlay.')}</p>
    ${data.policy.runs_per_month ? `<p>${t('按每月固定执行次数，估计在试算期内第几个月回本。没有一次投入或试算期内无法回本时，不显示月份。',
      'Payback month assumes a fixed number of runs each month. It is shown only for a positive outlay recovered within the run horizon.')}</p>` : ''}
    ${best?`<p class="pr-math">${esc(optionName(best))} · (${money(best.saving_yuan)} − ${money(best.per_run_yuan)}) × ${data.policy.runs} − ${money(best.upfront_yuan)} = ${money(best.net_yuan)}</p>`:''}
    <p>${t('只给净收益为正、符合复核与回收要求、停机已确认的方案排名。净收益相同时，依次比较复核小时、回收次数和一次投入，越少越优先。各方案互斥，收益不能相加。',
      'Only positive net savings within both limits qualify. Shutdown needs confirmation. Ties favor fewer review hours, faster payback, then lower outlay. Choose one plan. Do not add the savings.')}</p>
    <p>${t('预测截止','Forecast cutoff')} ${esc(data.forecast_as_of)} · ${esc(data.model)} · UTC</p>
    <p>${t('把方案逐小时的增减量套到前四个同星期几的负荷上。下方按日期列出需复核小时。每小时只计一次，原因可重叠，原有超限单列。四天也用于预测曲线，结果不代表故障概率。',
      'Apply the planned changes to four previous matching weekdays. Counts follow the dates below. Each hour counts once, even where flags overlap. Existing cap breaches are shown separately. These days also shape the forecast. Counts are not failure probabilities.')}</p>
    <p>${data.reference_dates.map(esc).join(' · ')}</p>
    ${rows.map(row=>hours(row,data.reference_dates)).join('')}
  </details>`;
}

export function ranking(data, live) {
  return `<div class="pr-top"><div>${lead(data)}</div>
    ${live?`<button class="secondary" id="priorityEdit" type="button">${t('调整成本和条件','Edit costs and limits')}</button>`:''}</div>
    <div class="pr-policy"><b>${source(data)}</b><span>${limits(data)}</span></div>
    ${comparison(data)}
    <p class="pr-caption">${t('竖线标出复核上限。按同样负荷和电价重复试算，金额为人民币。实际收益另看效果核验。',
      'The marker shows the review limit. Estimates repeat this load and tariff in CNY. Verified savings are tracked separately.')}
    ${live?t('选用后切换方案，分派时一并保存排序依据。','Select a plan to carry its comparison into a task.') :
      t('本地工作台可填自己的成本。','Enter your costs in the local workbench.')}</p>
    ${evidence(data)}`;
}

export function termsForm(data) {
  const p = data.policy;
  const integer = (k,label,min,max) => `<label>${label}<input name="${k}" type="number" value="${p[k]}" required min="${min}" max="${max}"></label>`;
  const field = (row,k,label) => `<label>${label}<input type="number" min="0" max="1000000000" step="0.01"
      name="${row.key}_${k}" value="${data.cost_source==='entered' ? (row[k]??'') : ''}"
      placeholder="${t('待填','Unknown')}" inputmode="decimal"></label>`;
  const options = data.items.filter(r=>!r.error).sort((a,b)=>a.key.localeCompare(b.key,'en',{numeric:true}));
  return `<form id="priorityForm">
    <div class="pr-policy-fields">
      ${integer('runs',t('可重复执行次数','Comparable runs'),1,10000)}
      ${integer('max_payback_runs',t('最多几次回本','Max runs to payback'),0,10000)}
      ${integer('max_review_hours',t('最多复核小时 / 96','Max review hours / 96'),0,96)}
      <label>${t('每月执行次数（选填）','Runs per month (optional)')}
        <input name="runs_per_month" type="number" min="1" max="31" value="${p.runs_per_month??''}"
          placeholder="${t('用于估算回本月份','To estimate payback month')}"></label>
    </div>
    <label class="pr-confirm"><input type="checkbox" name="example" ${data.cost_source==='example'?'checked':''}>
      ${t('沿用示例成本，只改上面的条件','Keep example costs and adjust only the limits above')}</label>
    <div id="priorityCosts" ${data.cost_source==='example'?'hidden':''}>
    <p>${t('按每个方案分别填成本（元）。留空表示未知，该方案暂不排名。确认没有新增成本时填 0。',
      'Enter CNY costs separately. Blank costs exclude that option. Use 0 only for a known zero cost.')}</p>
    ${options.map(row=>`<div data-cost="${row.key}" role="group" aria-labelledby="cost-${row.key}"><b id="cost-${row.key}">${esc(optionName(row))}</b>
      ${field(row,'upfront_yuan',t('一次性投入','Upfront cost'))}
      ${field(row,'per_run_yuan',t('每次执行成本','Cost per run'))}
      ${row.limits.idle_kw?`<label class="pr-confirm"><input type="checkbox" name="${row.key}_confirm_idle" ${row.confirm_idle?'checked':''}>
        ${t('确认该时段可停机且无需补产','Shutdown confirmed with no catch-up production')}</label>`:''}
    </div>`).join('')}
    </div>
    <div class="pr-buttons">
      <button type="submit" class="primary">${t('重新排序','Recalculate')}</button>
      <button type="button" id="priorityCancel">${t('取消','Cancel')}</button>
      ${data.cost_source==='entered'?`<button type="button" id="priorityExample">${t('恢复示例','Use example')}</button>`:''}
    </div>
  </form>`;
}

export function priorityRecord(data) {
  if (!data) return '';
  const row = data.items.find(r=>r.key===data.selected);
  return `<details class="op-priority"><summary>${t('方案优先级','Plan priority')} #${row.rank} · ${source(data)}</summary>
    <p>${limits(data)}</p>
    <p>${esc(optionName(row))} · ${t('预计净收益','Estimated net')} ${money(row.net_yuan)} ·
    ${t('回收期','Payback')} ${payback(row)} · ${t('需复核','Review')} ${row.risk.hours}/96 h</p>
    <p>(${money(row.saving_yuan)} − ${money(row.per_run_yuan)}) × ${data.policy.runs} − ${money(row.upfront_yuan)} = ${money(row.net_yuan)}</p>
    <p>${row.rank===1?esc(rationale(data,row)):t('首选方案','Top option')+' · '+esc(optionName(data.items[0]))}</p>
    <p>${t('排序试算单独保存，不计入实际收益。','The comparison stays separate from verified savings.')}</p>
  </details>`;
}

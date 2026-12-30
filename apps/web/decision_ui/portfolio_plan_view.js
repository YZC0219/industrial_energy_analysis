// Relative implementation days belong to the investment plan, not to the meter replay.
import {t} from './locale.js';
import {esc} from './evidence.js';
import {money, table} from './window_view.js';

export const planTitle = row => t(row.title || row.id, row.title_en || row.title || row.id);
export const modeName = mode => mode === 'staggered' ? t('错峰开工', 'Staggered starts') : t('同时开工', 'Parallel starts');
export const daySpan = row => {
  const a = row.start_day, b = row.end_day;
  if (a == null) return '—';
  if (a === 0) return t('即时', 'Instant');
  const days = a === b ? String(a) : `${a}–${b}`;
  return t(`第 ${days} 天`, `Day${a === b ? '' : 's'} ${days}`);
};
const people = n => t(`${n} 人`, n === 1 ? '1 person' : `${n} people`);
function bar(row, days, height = 100) {
  const x = 100 * (row.start_day - 1) / days, w = 100 * (row.end_day - row.start_day + 1) / days;
  return `<rect x="${x}%" width="${w}%" y="${100 - height}%" height="${height}%">
    <title>${esc(daySpan(row))} · ${people(row.staff)}</title></rect>`;
}

export function scheduleView(result, current = false) {
  const {summary:s, policy:p, selected, schedule} = result;
  if (!schedule || !selected.length) return '';
  const days = Math.max(1, p.max_lead_days);
  const ordered = [...selected].sort((a,b) => a.start_day - b.start_day || a.id.localeCompare(b.id));
  const titles = new Map(ordered.map(r => [r.id, planTitle(r)]));
  const rows = ordered.map(r => `<li data-project-id="${esc(r.id)}">
    <span>${esc(planTitle(r))}${result.source === 'custom' ? `<small>${esc(r.site)} · ${esc(r.id)}</small>` : ''}</span>
    <svg aria-hidden="true" class="op-track">${r.start_day ? bar(r, days) : ''}</svg>
    <span>${daySpan(r)} · ${people(r.staff)}</span>
  </li>`).join('');
  const load = schedule.map(r => bar(r, days, 100*r.staff/Math.max(p.staff_limit,1))).join('');
  const breakdown = schedule.map(r => [daySpan(r), `${r.staff} / ${p.staff_limit}`, r.project_ids.map(id=>titles.get(id)).join(' · ')]);
  return `<section ${current ? 'id="opOptSchedule"' : ''} class="op-schedule" aria-label="${t('人员排期', 'Crew schedule')}">
    <div class="op-intro"><strong>${t('人员排期', 'Crew schedule')}</strong>
      <span>${modeName(p.schedule_mode)} · ${s.staff_days} ${t('人天', 'person-days')}</span></div>
    <div class="op-capacity">
      <span>${t('每日用人', 'Daily staffing')}</span>
      <svg class="op-track" aria-hidden="true">${load}</svg>
      <span>${t('峰值', 'Peak')} ${s.peak_staff} / ${p.staff_limit}</span>
    </div>
    <ul>${rows}</ul>
    ${schedule.length ? `<details class="op-load-detail"><summary>${t('按时段核对人数', 'Check staffing by interval')}</summary>
      ${table([t('实施日', 'Workdays'), t('用人 / 上限', 'Staff / limit'), t('在做项目', 'Active projects')], breakdown)}
    </details>` : ''}
    <p>${t(`排期窗口 ${p.max_lead_days} 天。每项连续施工，按可共用人员估算，未计工种、转场和休息日。`,
      `${p.max_lead_days}-day window. Crews work consecutive days. Skills, travel and days off are not modeled.`)}</p>
  </section>`;
}

function compact(v) {
  if (v < 1000) return String(+v.toFixed(2));
  const [scale, unit] = v >= 1e9 ? [1e9, 'B'] : v >= 1e6 ? [1e6, 'M'] : [1e3, 'k'];
  return String(+(v / scale).toFixed(2)) + unit;
}

export function frontierView(result) {
  const points = result.frontier;
  if (!points || points.length < 2) return '';
  const adjusted = result.policy.risk_penalty_yuan > 0;
  const value = p => adjusted ? p.risk_adjusted_utility_yuan : p.total_net_yuan;
  const label = adjusted ? t('风险折减后净收益', 'Risk-adjusted net') : t('预计净收益', 'Projected net');
  const left = 79, right = 536, top = 20, floor = 138;
  const maxX = points.at(-1).budget_yuan, maxY = Math.max(...points.map(value));
  const x = p => left + (right - left) * p.budget_yuan / maxX;
  const y = p => maxY ? floor - (floor - top) * value(p) / maxY : floor;
  const grid = (maxY >= .04 ? [0, .5, 1] : maxY ? [0, 1] : [0]).map(f => {
    const yy = floor - (floor - top) * f;
    return `<line x1="${left}" x2="${right}" y1="${yy}" y2="${yy}" stroke="var(--rule)"/>
      <text x="${left-9}" y="${yy+5}" text-anchor="end">${compact(maxY*f)}</text>`;
  }).join('');
  const path = points.map((p,i) => `${i ? 'L' : 'M'}${x(p)},${y(p)}`).join(' ');
  const dots = points.map((p,i) => `
    ${p.is_current ? `<line x1="${x(p)}" x2="${x(p)}" y1="${top}" y2="${floor}" stroke="var(--primary)" stroke-dasharray="3 4"/>` : ''}
    <circle cx="${x(p)}" cy="${y(p)}" r="${p.is_current ? 6 : 3.8}" fill="${p.is_current ? 'var(--primary)' : 'var(--surface)'}"
      stroke="var(--primary)" stroke-width="2"><title>${money(p.budget_yuan)} → ${money(value(p))}</title></circle>
    ${i === 0 || i === points.length-1 || (p.is_current && p.budget_yuan < .78 * maxX)
      ? `<text x="${x(p)}" y="164" text-anchor="${i === points.length-1 ? 'end' : 'middle'}">${compact(p.budget_yuan)}</text>` : ''}`).join('');
  return `<section class="op-frontier-wrap">
    <div class="op-intro"><strong>${t('预算试算', 'Budget scenarios')}</strong>
      <span>${t('预算', 'Budget')} → ${label} ${t('（元）','(CNY)')}</span></div>
    <svg id="opOptFrontierSvg" role="img" aria-label="${t('不同预算下的', 'Budget vs. ')}${label}" viewBox="0 0 552 174" width="100%">
      ${grid}<path d="${path} L${right},${floor} L${left},${floor} Z" fill="var(--primary)" fill-opacity=".08"/>
      <path d="${path}" fill="none" stroke="var(--primary)" stroke-width="2.5" stroke-linejoin="round"/>${dots}
    </svg>
    <div class="op-frontier-pills" role="group" aria-label="${t('按此预算重算', 'Recalculate at this budget')}">
      ${points.map(p => `<button type="button" data-frontier-budget="${p.budget_yuan}" aria-pressed="${p.is_current}"
        class="${p.is_current ? 'primary' : 'secondary'}">${money(p.budget_yuan)} → ${money(value(p))}</button>`).join('')}
    </div>
    <p class="op-hint">${t('选一个预算重算，折线仅连接已计算的档位。', 'Select a budget to recalculate. Only marked points were solved.')}</p>
  </section>`;
}

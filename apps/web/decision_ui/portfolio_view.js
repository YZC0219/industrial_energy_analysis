// Actuals use inclusive observation dates. Expected amounts always refer to assigned plan days.
import {t} from './locale.js';
import {esc} from './evidence.js';
import {money, quantity, table} from './window_view.js';
import {horizon} from './period_view.js';

const energy = n => n == null ? '—' : quantity(n)+' kWh';
const plant = id => t('工厂 ','Site ')+id.slice(-1);
const count = n => t(`${n} 个计量日`,`${n} meter-days`);
const adjusted = t('多日校正','Multi-day');
const single = t('单日同价','One-day');
const names = [t('工厂','Site'),t('合计','Total'),adjusted,single,t('计量日','Meter-days'),t('少购电量 (kWh)','Avoided kWh')];

function summary(report) {
  const row = report.totals, all = row.confirmed;
  const multiple = row.multi_day;
  const selected = report.start_utc || report.end_utc ?
    `${esc(report.start_utc || '…')} → ${esc(report.end_utc || '…')} UTC` : t('全部实测日','All observation dates');
  const bySite = report.items.map(r=>[
    plant(r.site), money(r.confirmed.actual_saving_yuan),money(r.multi_day.actual_saving_yuan),
    money(r.single_day.actual_saving_yuan),r.confirmed.meter_days,quantity(r.confirmed.actual_saved_kwh)
  ]);
  const impacts = [
    [t('账单差额','Bill gap'), multiple.bill_difference_yuan],
    [t('电价影响','Rates'), multiple.price_effect_yuan],
    [t('生产负荷影响','Production'), multiple.production_effect_yuan],
    [t('气温影响','Weather'), multiple.weather_effect_yuan]
  ];
  return `<section aria-label="${t('核验汇总','Confirmed results')}">
    <div class="op-benefits" aria-live="polite">
      <div>${t('已核验实际收益','Confirmed savings')}<strong id="opNet" class="${all.actual_saving_yuan<0?'op-loss':''}">${money(all.actual_saving_yuan)}</strong>
        ${t(`${all.tasks} 项任务`,`${all.tasks} tasks`)} · ${count(all.meter_days)}</div>
      <div>${t('已核验少购电量','Grid imports avoided')}<strong id="opNetKwh">${energy(all.actual_saved_kwh)}</strong>
        ${t('负值代表多购电','Negative means extra imports')}</div>
    </div>
    ${!all.meter_days?`<p class="op-hint" role="status">${t('所选日期还没有可计入的现场核验记录。','No confirmed field observations in this range.')}</p>`:''}
    <div class="op-intro"><strong>${t('分厂收益','Savings by site')}</strong> CNY · ${selected}</div>
    ${table(names,bySite,'opSiteTotals')}
    <p class="op-hint">${t('每块表每天最多计一次。单日按同价差额统计，多日按校正差额统计。负收益保留，横线表示没有核验值。',
      'Each meter-day counts once. One-day reviews use the same rates. Multi-day reviews also adjust for operating conditions. Losses stay in totals. A dash means no confirmed value.')}</p>
    <details id="opEffects"><summary>${adjusted} ${money(multiple.actual_saving_yuan)} · ${single} ${money(row.single_day.actual_saving_yuan)}</summary>
      <p>${t('以下分解只包含多日核验。','Breakdown for multi-day reviews only.')}</p>
      <div class="op-deltas">${impacts.map(([name,value])=>`<div>${name}<strong>${money(value)}</strong></div>`).join('')}</div>
    </details>
    ${all.meter_days?`<details id="opObservations"><summary>${t('查看实测日明细','Observation details')} · ${count(all.meter_days)}</summary>
      <button type="button" class="secondary" id="opDownload">${t('导出筛选明细 ↓','Export selected days ↓')}</button>
      ${table(['UTC',names[0],t('核验周期','Review'),t('实际收益','Actual'),names[5],t('任务编号','Task ID')],
        report.days.map(d=>[d.date_utc,plant(d.site),horizon(d.window_days),money(d.actual_saving_yuan),
          quantity(d.actual_saved_kwh),d.task_id.slice(0,8)]),'opMeterDays')}
    </details>`:''}
  </section>`;
}

export function portfolioView(report) {
  const row = report.totals;
  return `<form id="opDates">
    <div class="op-pair">
      <label>${t('实测开始日','Observed from')} · UTC<input type="date" name="start" value="${esc(report.start_utc)}"></label>
      <label>${t('实测结束日','Observed through')} · UTC<input type="date" name="end" value="${esc(report.end_utc)}"></label>
    </div>
    <div class="op-submit"><button type="button" id="opClear" class="secondary">${t('全部日期','All dates')}</button>
      <button type="submit" class="primary">${t('筛选收益','Apply dates')}</button></div>
  </form>
  ${summary(report)}
  <section class="op-portfolio-plans">
    <div class="op-intro"><strong>${t('全部现场任务','All field tasks')} · ${row.field_tasks}</strong>
      <b id="opPlanTotal">${t('方案日预计','Plan-day estimate')} ${money(row.expected_saving_yuan)}</b></div>
    <p class="op-hint">${t('每项未取消的现场任务只取一天的预计收益。这部分不随实测日期筛选变化。',
      'Each non-cancelled field task contributes one plan day. Observation filters do not change these estimates.')}</p>
    ${table([names[0],t('任务数','Tasks'),t('预计收益','Estimate'),t('未核验','Open'),t('仅记录','No credit')],
      report.items.map(r=>[plant(r.site),r.field_tasks,money(r.expected_saving_yuan),r.pending,r.uncredited]),'opPlanBySite')}
    <p class="op-hint">${t(`已排除 ${row.rehearsals} 项演练和 ${row.cancelled} 项取消任务。`,
      `Excluded ${row.rehearsals} rehearsals and ${row.cancelled} cancelled tasks.`)}</p>
  </section>`;
}

// Export exactly one row per credited meter-day. Never repeat estimates or include free-text evidence.
export function exportObservations(report) {
  const moneyKeys = ['actual_saving_yuan','bill_difference_yuan','price_effect_yuan',
    'production_effect_yuan','weather_effect_yuan'];
  const rows = [['site','date_utc','task_id','window_days','actual_saved_kwh',...moneyKeys]];
  for (const row of report.days) {
    rows.push([row.site,row.date_utc,row.task_id,row.window_days,row.actual_saved_kwh.toFixed(6),
      ...moneyKeys.map(key=>row[key]==null?'':row[key].toFixed(2))]);
  }
  const content = rows.map(row=>row.join(',')).join('\r\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\ufeff'+content],{type:'text/csv;charset=utf-8'}));
  link.download = `EnergyTrace-actuals-${report.start_utc||'first'}-${report.end_utc||'last'}-UTC.csv`;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),2000);
}

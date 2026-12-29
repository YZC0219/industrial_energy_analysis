// Private evidence and verification views, served only by the local decision platform.
import {t} from './locale.js';
import {esc, num} from './evidence.js';
import {accuracy, basis, horizon, reason, sourceNote} from './period_view.js';

export const money = v => v == null ? '—' : v < 0 ? '−¥'+num(-v) : '¥'+num(v);
export const quantity = v => v == null ? '—' : v.toLocaleString('en-US',{maximumFractionDigits:6});
export const range = period => `${esc(period.start_utc)} → ${esc(period.date_utc)}`;
export function table(columns, rows, id='') {
  return `<div class="table-wrap" tabindex="0" id="${id}"><table><thead><tr>
    ${columns.map(s=>`<th scope="col">${esc(s)}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(([label,...values])=>`<tr><th scope="row">${esc(label)}</th>
      ${values.map((v,i)=>`<td data-label="${esc(columns[i+1])}">${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

export function evidence(site, before) {
  const base = '/api/v2/decisions/opsd/'+esc(site);
  return `<fieldset class="op-data">
    <legend>${before ? t('整改前实测','Before implementation') : t('整改后实测','After implementation')}</legend>
    <p id="opCsvHelp"></p>
    <div id="opSheet" class="op-pair">
      <label>${t('模板起始日（可选）','Template start (optional)')}<input type="date" name="templateStart"></label>
      ${before ? `<label>${t('模板基准天数','Baseline template')}<select name="training">
        ${[28,56,84].map(n=>`<option value="${n}">${horizon(n)}</option>`).join('')}</select></label>` : ''}
    </div>
    <div class="op-links">
      <a id="opMeterLink" href="${base}/measurement.csv" download>${t('逐时读数 CSV ↓','Hourly readings CSV ↓')}</a>
      <a id="opDriverLink" href="${base}/drivers.csv" download>${t('每日工况 CSV ↓','Daily conditions CSV ↓')}</a>
    </div>
    <div class="op-pair">
      <label>${t('数据来源或抄表单号','Source or reading ID')}<input name="source" required maxlength="1200"></label>
      <label>${t('电表读数文件','Meter file')}<input name="meterFile" type="file" accept=".csv,text/csv" required></label>
    </div>
    <div id="opDrivers" class="op-pair">
      <label>${t('生产与气温记录来源','Production and weather source')}<input name="driverSource" required maxlength="1200"></label>
      <label>${t('每日工况文件','Daily conditions file')}<input name="driverFile" type="file" accept=".csv,text/csv" required></label>
    </div>
  </fieldset>`;
}

export function configureEvidence(form, days, field) {
  const el = form.elements;
  const multi = days > 1, before = !!el.training;
  for (const id of ['opDrivers','opSheet','opDriverLink']) {
    const section = form.querySelector('#'+id);
    section.hidden = !multi;
    section.querySelectorAll('input,select').forEach(node=>node.disabled = !field || !multi);
  }
  const help = form.querySelector('#opCsvHelp');
  function refresh() {
    const n = multi && before ? +el.training.value : days;
    const query = new URLSearchParams({days:n});
    if (multi && el.templateStart.value) query.set('start',el.templateStart.value);
    for (const link of form.querySelectorAll('.op-links a')) link.search = multi ? query.toString() : '';
    help.textContent = multi ?
      t(`连续 ${n} 个完整 UTC 日。电表文件每天 24 行，填购电量和电价。工况文件每天一行，填当日产量、统一单位和日均温度（°C）。两表的实测标记均填 measured。`,
        `Use ${n} consecutive, completed UTC days. Enter 24 hourly readings and rates per day, plus one daily output, unit and mean °C. Use the same unit and mark both files measured.`) :
      t('填一个完整 UTC 日的 24 个小时，列明购电量、当时电价和 measured 标记。','Enter 24 hourly readings for one completed UTC day with rates in CNY/kWh and quality measured.');
  }
  el.templateStart.oninput = refresh;
  if (before) el.training.onchange = refresh;
  refresh();
}

export function modelDetails(base) {
  const m = base.model, slopes = m.coefficients;
  const pct = x => x == null ? '—' : num(x)+'%';
  const interval = array => array?.map(quantity).join(' – ') ?? '—';
  return `<details id="opModel" ${m.issues.length?'open':''}>
    <summary>${t('基准期与校正依据','Baseline and adjustment')} · ${horizon(m.baseline_days)}</summary>
    <p>${range(base)} UTC · ${esc(base.source)}<br>${esc(base.driver_source)}</p>
    ${base.kind==='replay'?`<p>${basis(base.production_basis)} ${sourceNote}</p>`:''}
    <p>${t('用最后 7 天验证，之后用全部基准日固定系数。天气按日均温偏离 18 °C 的度数，分别估计采暖和制冷影响。',
      'The final seven baseline days test accuracy. The frozen fit then uses the full baseline and separate heating and cooling degrees relative to 18 °C.')}</p>
    <p>${t('留出周','Holdout')} ${esc(m.holdout_start)} → ${esc(m.trained_through)} ·
      WAPE ${pct(m.holdout_wape_pct)} · ${t('只按星期匹配','Weekday only')} ${pct(m.weekday_wape_pct)}</p>
    <p>${t('气温范围','Temperature range')} ${interval(m.temperature_range_c)} °C
      ${m.production_range?` · ${t('生产负荷范围','Operating range')} ${interval(m.production_range)} ${esc(base.unit)}`:''}</p>
    ${slopes ? `<p>${t('单位变化对应的购电量（kWh）','Change in kWh per unit')} ·
      ${t('生产负荷','Production')} ${quantity(slopes.production)} ·
      ${t('采暖','Heating')} ${quantity(slopes.heating)} · ${t('制冷','Cooling')} ${quantity(slopes.cooling)}</p>`:''}
    ${m.issues.length?`<p class="op-warning">${reason(m.issues)} ${t('仅可记录对比。','Comparison only.')}</p>`:''}
  </details>`;
}

export function comparisonPeriod(r, base, observed) {
  const good = !r.issues.length;
  const reference = good ? t('校正基准','Adjusted baseline') : t('同星期基准','Weekday baseline');
  const prod = base.production_basis==='machine_proxy' ? t('机器电量','Machines') : t('产量','Output');
  const hasProduction = base.production_basis!=='unavailable';
  const value = n=>n==null?'—':quantity(n)+' kWh';
  const title = r.kind==='field'?t('多日效果核验','Multi-day review'):t('多日历史演练','Historical review');
  const measures = [
    [t('电价影响','Rates'), money(r.price_effect_yuan)],
    ...(hasProduction ? [[t('生产负荷影响','Production'), money(r.production_effect_yuan)]] : []),
    [t('气温影响','Temperature'),money(r.weather_effect_yuan)],
    [t('校正后差额','Adjusted gap'),money(r.adjusted_difference_yuan)]
  ];
  return `<section class="op-review" aria-labelledby="opCompare">
    <h3 id="opCompare">${title} · ${horizon(r.window_days)}</h3>
    <p class="op-hint">${t('基准期','Baseline')} ${range(base)} · ${t('观察期','Observed')} ${range(observed)} UTC</p>
    ${!good ? `<p class="op-warning" role="status">${reason(r.issues)} ${t('保留原始对比，本次不计收益。','Original comparison only. No credit for this period.')}</p>` : ''}
    ${accuracy(r,base.model)}
    ${base.kind==='replay'?`<p class="op-hint">${basis(base.production_basis)}
      ${t('两期沿用方案日的分时电价，演练不计实际收益。','Both periods use the plan-day rates. A rehearsal earns no credit.')}</p>`:''}
    ${table([t('期间','Period'),t('购电量','Imports')+' (kWh)',t('电费','Bill')+' (CNY)'],[
      [t('同星期基准','Weekday baseline'),quantity(r.baseline_kwh),money(r.before_yuan)],
      [t('校正基准','Adjusted baseline'),quantity(r.corrected_baseline_kwh),money(r.corrected_baseline_yuan)],
      [t('观察期实测','Observed'),quantity(r.observed_kwh),money(r.after_yuan)]
    ],'opCompareTable')}
    <div class="op-intro op-split"><strong>${t('账单差额','Bill change')} ${money(r.bill_difference_yuan)}</strong>
      <span>${t('校正后少购电量','Adjusted imports avoided')} ${value(r.adjusted_difference_kwh)}</span></div>
    <div class="op-deltas">${measures.map(([label,amount])=>`<div>${label}<strong>${amount}</strong></div>`).join('')}</div>
    <p class="op-hint">${t('同星期基准取整改前各星期几的均值，按观察天数合计。先按观察期电价重算，再按工况调整。校正基准减实测为校正差额，负值表示多付费。',
      'Weekday means are summed over the observation dates, repriced at observed rates and adjusted for conditions. Adjusted bill minus observed bill is the gap. Negative means higher cost.')}</p>
    <div class="plot-key"><span class="ref">${reference}</span><span class="actual">${t('逐日实测','Daily observations')}</span> · kWh</div>
    <div class="meter-plot" id="opCurve" role="slider" tabindex="0" aria-valuemin="0" aria-valuemax="${r.window_days-1}"
      aria-label="${t('每日购电量，左右键切换日期','Daily imports, use the arrow keys to change day')}"></div>
    <p class="point-note"></p>
    <details><summary>${t('每日工况与购电量','Daily inputs and imports')} · kWh</summary>
      <p>${range(observed)} · ${esc(observed.source)} · ${esc(observed.driver_source)}</p>
      ${table(['UTC', ...(hasProduction?[prod+' ('+base.unit+')']:[]),'°C',t('基准','Base'),t('校正','Adjusted'),
        t('实测','Observed'),t('校正差额','Gap')], r.daily.map(d=>[d.date_utc, ...(hasProduction?[quantity(d.production)]:[]),
          quantity(d.temp_c),quantity(d.baseline_kwh),quantity(d.corrected_baseline_kwh),quantity(d.observed_kwh),
          quantity(d.adjusted_difference_kwh)]),'opDayEnergy')}
    </details>
    <details><summary>${t('每日电费差额分解','Daily bill breakdown')} · CNY</summary>
      ${table(['UTC',t('账单差额','Bill gap'),t('电价','Rates'),...(hasProduction?[t('生产','Production')]:[]),
        t('气温','Weather'),t('校正差额','Adjusted gap')],r.daily.map(d=>[d.date_utc,money(d.bill_difference_yuan),
          money(d.price_effect_yuan),...(hasProduction?[money(d.production_effect_yuan)]:[]),
          money(d.weather_effect_yuan),money(d.adjusted_difference_yuan)]),'opDayBills')}
    </details>
    ${modelDetails(base)}
  </section>`;
}

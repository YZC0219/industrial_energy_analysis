// Read-only period comparisons. Published files contain neither field data nor ledger IDs.
import {t} from './locale.js';
import {esc, num} from './evidence.js';

const warnings = {
  confounded:t('几个因素同步变化，无法分开计算影响。','The effects cannot be separated reliably.'),
  negative_production:t('产量与购电量的关系异常，请核对生产记录。','Unexpected production response. Check the production log.'),
  untested_driver:t('留出的最后一周出现了训练期没有的工况。','The last week contains a condition absent from training.'),
  empty_holdout:t('最后一周购电量为零，无法验证误差。','The final week has zero imports, so error cannot be validated.'),
  weak_holdout:t('留出周的误差超过 20% 或高于只按星期匹配的误差。','Holdout error exceeded 20% or the weekday-only error.'),
  temperature_range:t('有气温超出基准期范围。','Temperature fell outside the baseline range.'),
  production_range:t('有生产负荷超出基准期范围。','Operating load fell outside the baseline range.'),
  unsupported_driver:t('相同星期几的样本不足以估计这次工况变化。','The weekday samples cannot explain this operating change.'),
  invalid_reference:t('无法得到有效的校正用电曲线。','The corrected profile is not physically usable.')
};
export const reason = codes => codes.map(k=>warnings[k] || t('无法可靠校正。','Adjustment unavailable.')).join(' ');
export const horizon = n => n===1?t('单日','One day'):t(`${n} 天`,`${n} days`);
export const basis = kind => kind==='machine_proxy' ?
  t('用 5 路机器电量表示开工强度，缺少实际产量。','Five machine meters indicate activity. Actual output is unknown.') :
  t('没有生产记录，仅校正天气。','Only weather can be adjusted. Production logs are unavailable.');
export const sourceNote = `<a href="https://open-meteo.com/en/docs/historical-weather-api" target="_blank" rel="noopener noreferrer">Open-Meteo · ERA5 ↗</a> · Konstanz ·
  <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer">CC BY 4.0</a>`;

const samples = {industrial1:'2016-12-01',industrial2:'2016-12-01',industrial3:'2016-03-12'};
const cache = new Map();

async function load(site, signal) {
  if (cache.has(site)) return cache.get(site);
  const path = document.body.hasAttribute('data-static') ? './' : '/opsd/';
  const res = await fetch(path+site+'.reviews.json', {signal});
  if (!res.ok) throw new Error('unavailable');
  const data = await res.json();
  if (data.site !== site || data.baseline_days !== 28 || !data.days) throw new Error('unavailable');
  if (!signal.aborted) cache.set(site, data);
  return data;
}

export function accuracy(row, model) {
  if (row.mean_gap_kwh==null || model.holdout_mae_kwh==null) return '';
  const numbers = t('校正后日均净差额的绝对值','Absolute net gap per day')+' '+num(row.mean_gap_kwh,3)+' kWh · '+
    t('留出周日均绝对误差','Holdout MAE')+' '+num(model.holdout_mae_kwh,3)+' kWh';
  const reminder = t('差额没有超过历史误差，先核对班次和设备记录。移峰省下的电费请另看逐时电价。',
    'The gap is within the historical error. Check shifts and equipment logs. Review hourly rates separately for load shifting.');
  return `<p class="period-error">${numbers}</p>${row.within_error?`<p class="period-warning">${reminder}</p>`:''}`;
}

function components(row) {
  const parts = row.production_effect_kwh==null ? [] : [
    t('开工强度','Activity')+' '+num(row.production_effect_kwh,3,true)+' kWh'
  ];
  parts.push(t('气温','Weather')+' '+num(row.weather_effect_kwh,3,true)+' kWh');
  return `<p id="periodParts">${t('对购电差额的影响','Contributions to the gap')} · ${parts.join(' · ')}<br>
    ${t('正值表示少购，负值表示多购。校正后基准为','Positive means lower imports, negative means higher imports. Adjusted baseline')} ${num(row.corrected_baseline_kwh,3)} kWh</p>`;
}

function result(data, stamp, days) {
  const base = data.days[stamp], window = base?.periods[days];
  if (!window) return `<p>${t(`基准期或这 ${days} 天的读数不全。可以换一天，或缩短观察期。`,
    `Incomplete readings for the baseline or the ${days} days. Try a shorter period or another start date.`)}</p>`;
  const value = window.adjusted_difference_kwh;
  const description = value == null ? t('暂不校正','Unavailable') :
    value < 0 ? t('校正后多购','More than adjusted') : value > 0 ? t('校正后少购','Less than adjusted') : t('校正后无变化','No change');
  return `<div class="period-range">
    <div>${t('基准期','Baseline')} · ${esc(base.start)} → ${esc(base.end)}</div>
    <div>${t('观察期','Observed')} · ${esc(stamp)} → ${esc(window.end)} UTC</div>
  </div>
  <div class="period-metrics">
    <div>${t('按星期匹配的基准','Weekday baseline')}<b>${num(window.reference_kwh,3)} <small>kWh</small></b></div>
    <div>${t('实测购电','Metered imports')}<b>${num(window.observed_kwh,3)} <small>kWh</small></b></div>
    <div>${description}<b id="periodDelta" class="${value<0?'more':''}">${value == null?'—':num(Math.abs(value),3)+' <small>kWh</small>'}</b></div>
  </div>
  ${window.issues.length ? `<p class="period-warning">${reason(window.issues)}</p>` : components(window)+accuracy(window,base)}
  <p>${t('观察期均温','Mean temperature')} ${num(window.mean_temp_c)} °C ·
    ${t('留出周误差 WAPE','Holdout WAPE')} ${base.holdout_wape_pct == null?'—':num(base.holdout_wape_pct)+'%'} ·
    ${basis(data.production_basis)}</p>`;
}

export function periodPanel(root, plan, signal, selectDate, assign) {
  const box = root.querySelector('#shiftPeriods');
  const {site, date_utc:stamp} = plan;
  const target = box.querySelector('[role="status"]');
  const controls = box.querySelector('.period-controls');
  const sample = box.querySelector('#periodSample');
  const button = box.querySelector('#periodAssign');
  const example = samples[site];
  let loaded, active = 7;
  sample.textContent = t(`看 ${example} 示例`,`Try ${example}`);
  sample.onclick = ()=>selectDate(example);
  if (button) button.onclick = ()=>assign({...plan,window_days:active});
  function show(days) {
    active = days;
    controls.querySelectorAll('[data-days]').forEach(b=>b.setAttribute('aria-pressed', String(+b.dataset.days===days)));
    const record = loaded.days[stamp]?.periods[days];
    sample.hidden = stamp===example || Boolean(record && !record.issues.length);
    if (button) button.hidden = !record;
    target.innerHTML = result(loaded,stamp,days);
  }
  async function read() {
    if (loaded || signal.aborted) return;
    target.textContent = t('正在读取历史窗口…','Loading historical periods…');
    try {
      loaded = await load(site,signal);
      if (signal.aborted) return;
      controls.hidden = false;
      show(active);
    } catch {
      if (signal.aborted) return;
      loaded = null;
      target.innerHTML = `<p>${t('多日读数暂时无法读取。','Period data unavailable.')}</p>
        <button type="button" class="secondary">${t('重试','Retry')}</button>`;
      target.querySelector('button').onclick = read;
    }
  }
  controls.querySelectorAll('[data-days]').forEach(b=>b.onclick = ()=>show(+b.dataset.days));
  box.ontoggle = ()=>{ if (box.open) read(); };
}

export function periodMarkup(canAssign) {
  return `<details id="shiftPeriods">
    <summary>${t('多日核验演练','Multi-day review')} · ${t('7 / 14 / 28 天','7 / 14 / 28 days')}</summary>
    <p>${t('观察期从方案日开始。跳过前一天，再往前取 28 天，分别算出周一到周日的平均购电量。这里只比较历史读数，演练不计收益。',
    'Observe from the plan date. Skip the preceding day and match weekdays in the prior 28 days. This historical comparison earns no credit.')}</p>
    <div class="period-controls shift-picker" role="group" aria-label="${t('观察天数','Observation period')}" hidden>
      ${[7,14,28].map(n=>`<button type="button" data-days="${n}">${horizon(n)}</button>`).join('')}
    </div>
    <div role="status"></div>
    <div class="period-actions">
      <button type="button" id="periodSample" hidden></button>
      ${canAssign ? `<button type="button" class="secondary" id="periodAssign" aria-haspopup="dialog" hidden>${t('按此周期分派','Assign this period')}</button>` : ''}
    </div>
    <p>${sourceNote}</p>
  </details>`;
}

import {t, hh, windowLabel} from './locale.js';
import {esc, num} from './evidence.js';
import {live, shiftPlanner} from './shift.js';
import {dailyCurve, hourlyCurve} from './curves.js';
import {selection, models, basisText, backtestPanel, evidencePanel} from './model_review.js';

const $ = id => document.getElementById(id);
const view = $('electricity');
const params = new URLSearchParams(location.search);
const sites = ['industrial1', 'industrial2', 'industrial3'];
const labels = {
  high:t('偏高','High'), low:t('偏低','Low'), unavailable:t('停用','Excluded'), normal:t('范围内','In range'),
  calibrating:t('阈值积累中','Calibrating'), insufficient_history:t('历史不足','Short history')
};
const fmt = v => num(v, 3);
const signed = v => num(v, 3, true);
const sum = values => values.reduce((a, b) => a+b, 0);
const flagged = d => ['high', 'low'].includes(d.status);
const badge = d => `<span class="reading-tag ${d.status}">${labels[d.status]}</span>`;
const slider = (id, label) => `<div id="${id}" class="meter-plot" tabindex="0" role="slider" aria-label="${label}"
    aria-valuemin="0" aria-valuenow="0" aria-describedby="plot-help"></div><p class="point-note"></p>`;
let data, days, chosen, start, generation = 0;
let registry = new Map();
const cache = new Map();
let shifting = params.get('view') === 'shift';
const inWorkspace = document.body.hasAttribute('data-plant-workspace');
let auto = inWorkspace ? params.get('forecast') === 'auto' : params.get('mode') !== 'baseline';

view.innerHTML = `
  <aside id="meterRail" aria-label="${t('购电回放筛选','Meter filters')}">
    <div class="site-picker">
      <label for="site">${t('公开电表 · 德国康斯坦茨','Konstanz, Germany · OPSD')}</label>
      <select id="site" aria-label="${t('选择真实工厂','Select industrial site')}">
        ${sites.map((key, i) => `<option value="${key}">${t('工厂','Site')} ${i+1} · ${t('购电总表','Grid meter')}</option>`).join('')}
      </select>
      <p class="muted" id="extent"></p>
    </div>
    <div class="case-tools">
      <div class="spread"><h2>${t('待查日期','Review')} <span id="caseCount"></span></h2>
        <button id="openCases" aria-controls="cases" aria-expanded="false">${t('展开列表 ↓','List ↓')}</button>
      </div>
      <div class="case-filter">
        <select id="kind" aria-label="${t('筛选待查类型','Filter days')}">
          <option value="flags">${t('全部异常','All flags')}</option><option value="high">${t('偏高','High')}</option><option value="low">${t('偏低','Low')}</option>
          <option value="lead">${t('分表线索','Meter leads')}</option>
          <option value="unavailable">${t('未通过对账','Excluded')}</option><option value="estimated">${t('涉及插补','Estimates')}</option><option value="all">${t('全部日期','All dates')}</option>
        </select>
        <select id="order" aria-label="${t('列表排序','Sort records')}"><option value="delta">${t('偏差绝对值 ↓','Largest error')}</option><option value="time">${t('最近日期 ↓','Newest first')}</option></select>
      </div>
    </div>
    <div id="cases"></div>
  </aside>
  <section id="meterBody" aria-label="${t('电网购电曲线与分析','Grid import analysis')}" tabindex="-1">
    <p id="loadState" role="status">${t('正在读取公开电表…','Loading meter…')}</p>
    <article id="meterArticle" hidden>
      <div class="spread meter-heading">
        <div><div class="kicker"><b>${t('OPSD 历史回放','OPSD history')}</b><span id="code"></span><span>UTC</span></div>
          <h1 id="title"></h1></div>
        <div class="date-step">
          <button id="prevDay" aria-label="${t('前一天','Previous day')}">‹</button><input id="date" type="date" aria-label="${t('查看日期','Inspect date')}">
          <button id="nextDay" aria-label="${t('后一天','Next day')}">›</button>
        </div>
      </div>
      <div class="meter-views" role="group" aria-label="${t('购电工作区','Grid workspace')}">
        <button type="button" id="viewAnalysis" aria-controls="readingPanel meterEvidence">${t('购电分析','Meter analysis')}</button>
        <button type="button" id="viewShift" aria-controls="shiftPanel">${t('移峰节电','Load shifting')}</button>
        ${live ? `<button type="button" id="opTasks" aria-haspopup="dialog">${t('整改台账','Tasks')}</button>` : ''}
      </div>
      <div class="power-sheet">
        <div class="forecast-head">
          <div class="policies" role="group" aria-label="${t('选择预测和异常判断方式','Forecast and alert policy')}">
            <button type="button" id="modeAuto">${models.auto}</button>
            <button type="button" id="modeBaseline">${t('四周基准','Baseline')}</button>
          </div>
          <button type="button" id="showIssue" aria-expanded="false" aria-controls="issuePanel">
            <span id="policyTitle"></span><b>${t('查看依据','How it works')}</b>
          </button>
        </div>
        <section id="issuePanel" hidden></section>
        <section id="shiftPanel" hidden aria-label="${t('移峰与节电试算','Shift and curtailment planner')}"></section>
        <div id="readingPanel">
          <div class="meter-numbers" id="numbers" aria-live="polite"></div>
          <section class="chart-section">
            <div class="spread curve-actions">
              <h2>${t('日购电量','Daily imports')} <small>kWh</small></h2>
              <div class="line">
                <select id="compare" aria-label="${t('选择对照曲线','Comparison series')}">
                  <option value="forecast_kwh">${t('当前预测','Active forecast')}</option>
                  <option value="last_week_kwh">${models.last_week}</option>
                  <option value="median4">${models.median4}</option>
                  <option value="weighted4">${models.weighted4}</option>
                  <option value="ridge">${models.ridge}</option>
                </select>
                <select id="span" aria-label="${t('显示天数','Visible days')}">
                  <option value="14">${t('14 天','14 days')}</option><option value="30" selected>${t('30 天','30 days')}</option>
                  <option value="90">${t('90 天','90 days')}</option><option value="all">${t('完整历史','Full history')}</option>
                </select>
              </div>
            </div>
            <div class="plot-key"><span class="actual">${t('实际购电','Actual')}</span><span class="ref" id="reference"></span>
              <span class="up">○ ${t('偏高','High')}</span><span class="down">◆ ${t('偏低','Low')}</span><span id="gapKey">× ${t('停用','Excluded')}</span></div>
            ${slider('trend', t('日购电量，方向键预览，回车选择日期','Daily imports. Arrow keys to preview, Enter to select.'))}
            <div class="spread plot-controls">
              <button id="older" aria-label="${t('上一段日期','Previous period')}">←</button><span id="period"></span>
              <button id="newer" aria-label="${t('下一段日期','Next period')}">→</button>
            </div>
            <p class="muted" id="plot-help">${t('点选日期查看小时数据，方向键预览、回车选中。切换对照曲线不改变顶部选定的异常判断方式。','Select a day or use arrow keys and Enter. Changing the comparison line keeps the alert policy selected above.')}</p>
          </section>
        </div>
      </div>
      <div id="meterEvidence">
        <section id="attribution" class="power-sheet" hidden></section>
        <div class="meter-pair">
          <section class="power-sheet hour-panel">
            <div class="spread"><h2>${t('小时购电量','Hourly imports')} <small>kWh</small></h2><span class="muted" id="hourDate"></span></div>
            <div id="hourDetail">
              <div class="plot-key"><span class="actual">${t('当日','Selected day')}</span><span class="ref" id="prior"></span>
                <span class="up" id="estKey">▬ ${t('涉及插补','Estimates')}</span></div>
              ${slider('hourly', t('小时购电量，方向键查看每小时读数','Hourly imports. Use arrow keys to inspect hours.'))}
              <p class="muted" id="hourNote"></p>
            </div>
            <p id="noHours" class="notice alert" hidden></p>
          </section>
          <section class="power-sheet case-detail" id="why"></section>
        </div>
        <section class="power-sheet review-panel">
          <div class="spread"><h2>${t('多模型回测','Forecast backtest')}</h2><button class="secondary" id="csv">${t('导出逐日数据 ↓','Export daily CSV ↓')}</button></div>
          <div id="backtestPanel"></div>
          <p id="screenSummary" class="muted"></p>
          <details id="legacyCheck">
            <summary>${t('四周基准与上周同期的原始对比','Original baseline comparison')}</summary>
            <div id="comparison"></div>
          </details>
          <details><summary>${t('数据来源与计算方法','Data and methods')}</summary>
            <p>${t('预测只使用本站的电网购电总表。光伏、储能和设备分表只用于核对变化，不累加到购电总量。数据按 UTC 自然日统计，原始数据含发布方插补值。橙色短线表示该小时有分钟区间使用了插补读数。', 'Forecasts use only the site\'s grid imports. Solar, battery and equipment meters are checked separately for corroboration. Dates use UTC. Orange underlines mark hours where a minute interval uses an estimate from the source.')}</p>
            <p>${t('每周日为本厂选定下周的模型，也可固定使用四周中位数。两种模式按各自的历史误差判断异常。每天结束后，把当日绝对误差与此前 56 天内绝对误差的第 95 百分位比较。至少需要 28 个有效误差。偏差只是排查线索，故障需要另找证据。', 'Each site selects a model on Sunday for the next week. The fixed baseline uses the four preceding matching weekdays. Each policy uses its own error history. Daily absolute errors above the 95th percentile of the prior 56 days are flagged, with at least 28 valid errors. A flag is a lead to investigate.')}</p>
            <p>${live ? t('在移峰节电中分派任务，切换电表可查看各自的整改记录。','Assign a plan under Load shifting. Each meter has its own task history.') :
              t('本页为只读历史回放。整改任务与节能核验在本地工作台单独处理。','Read-only historical replay. The local app handles tasks and savings reviews separately.')}</p>
            <p><a href="https://data.open-power-system-data.org/household_data/2020-04-15/" target="_blank" rel="noopener noreferrer">Open Power System Data · Household Data 2020-04-15 ↗</a> · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer">CC BY 4.0 ↗</a> · ${t('能迹按小时汇总并计算预测偏差','Hourly aggregation and forecast errors by EnergyTrace')}</p>
          </details>
        </section>
      </div>
    </article>
  </section>`;

let taskDesk;
async function openTasks(plan, taskId=null) {
  const meter = data, ticket = generation;
  if (!live || !meter) return;
  try {
    taskDesk ??= await import('/decisions/opsd_tasks.js');
    if (ticket !== generation || meter !== data) return;
    taskDesk.open(meter.site, meter.meter, plan, {
      taskId, date_utc:days[chosen]?.date_utc, mode:auto ? 'auto' : 'baseline'
    });
  } catch {
    $('loadState').hidden = false;
    $('loadState').textContent = t('台账未能加载，请刷新重试。','Could not load tasks. Refresh to retry.');
  }
}
if (live) {
  const css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = '/decisions/opsd_tasks.css';
  document.head.append(css);
  $('opTasks').onclick = () => openTasks();
}
const planner = shiftPlanner($('shiftPanel'), date => choose(registry.get(date), true), syncSelection, openTasks);
$('viewShift').onclick = () => switchView(true);
$('viewAnalysis').onclick = () => switchView(false);

function switchView(open) {
  if (shifting === open) return;
  shifting = open;
  choose(chosen);
}

function expand(open) {
  $('meterRail').classList.toggle('show-cases', open);
  $('openCases').setAttribute('aria-expanded', String(open));
  $('openCases').textContent = open ? t('收起列表 ↑','Close ↑') : t('展开列表 ↓','List ↓');
}
function markChoice() {
  $('cases').querySelector('[aria-current]')?.removeAttribute('aria-current');
  $('cases').querySelector(`[data-day="${chosen}"]`)?.setAttribute('aria-current', 'date');
}
function list() {
  const key = $('kind').value;
  $('cases').setAttribute('aria-label', $('kind').selectedOptions[0].text);
  const filtered = days.filter(d => {
    if (key === 'flags') return flagged(d);
    if (key === 'lead') return !!d.attribution?.channels?.lead;
    if (key === 'estimated') return sum(d.estimated) > 0;
    return key === 'all' || d.status === key;
  });
  const magnitude = d => d.error_kwh == null ? -1 : Math.abs(d.error_kwh);
  filtered.sort((a, b) => ($('order').value === 'delta' ? magnitude(b)-magnitude(a) : 0)
    || b.date_utc.localeCompare(a.date_utc));
  $('caseCount').textContent = filtered.length;
  $('cases').innerHTML = filtered.map(d => `
    <button data-day="${registry.get(d.date_utc)}"><span class="spread"><b>${d.date_utc}</b>${badge(d)}</span>
    <span class="spread"><small>${d.error_kwh == null ? t('暂无偏差','No error yet') : t('预测偏差','Forecast error')}</small>
    <strong>${d.error_kwh == null ? '—' : signed(d.error_kwh)+' kWh'}</strong></span></button>`
  ).join('') || `<p class="muted">${t("该电表没有符合条件的日期。","No matching days.")}</p>`;
  $('cases').scrollTop = 0;
  markChoice();
}

function overview() {
  const m = data.summary;
  const stats = auto ? data.backtest.summary : m;
  $('backtestPanel').innerHTML = backtestPanel(data.backtest.summary);
  const title = auto ? models.auto : models.median4;
  $('screenSummary').textContent = t(
    `${title}共筛查 ${stats.screened_days} 天，偏高 ${stats.high_days} 天，偏低 ${stats.low_days} 天。筛查保留并标注涉及插补的日期。`,
    `${title} screened ${stats.screened_days} days, with ${stats.high_days} high and ${stats.low_days} low. Estimates are marked and remain in the screening history.`
  );
  const pair = [[t('四周中位数','4-week median'), m.mae_kwh], [t('上周同期','Last week'), m.last_week_mae_kwh]];
  const max = Math.max(...pair.map(x => x[1]), .001);
  $('comparison').innerHTML = `
    <p>${t(`${m.valid_days} 天通过对账，${days.length-m.valid_days} 天停用。两种方法在同样的 ${m.scored_days} 天比较平均绝对误差（MAE），越低越好。`,`${m.valid_days} valid days and ${days.length-m.valid_days} excluded. Mean absolute error (MAE) over the same ${m.scored_days} days. Lower is better.`)}</p>
    ${pair.map(([name, error]) => `<div class="mae"><span>${name}</span>
      <svg width="100%" height="9" aria-hidden="true"><rect width="${100*error/max}%" height="9" rx="3" fill="${error<max ? 'var(--chart)' : 'var(--ghost)'}"/></svg>
      <b>${fmt(error)} kWh</b></div>`).join('')}
    <p>${t(`共筛查 ${m.screened_days} 天。相对四周预测，${m.high_days} 天偏高，${m.low_days} 天偏低。`,`Screened ${m.screened_days} days. ${m.high_days} flagged high and ${m.low_days} low against the four-week forecast.`)}</p>`;
}

function invalidReason(day) {
  const q = day.quality;
  const facts = [
    q.missing_intervals && `${q.missing_intervals} ${t('个分钟区间缺少完整读数','minute intervals missing')}`,
    q.counter_drops && `${q.counter_drops} ${t('次累计值回退','counter drops')}`,
    q.spikes && `${q.spikes}${t(' 次单分钟电量超过 50 kWh',' spikes above 50 kWh per minute')}`
  ].filter(Boolean);
  return (facts.join(t('，',', ')) || t('小时合计与全天读数不符','Daily total mismatch'))
    + t('。当天停用，未用零值补齐。','. Excluded from the analysis. Missing readings stay missing.');
}

function explanation(day) {
  const headline = {
    high: t('实际购电高于预期','Above forecast'), low: t('实际购电低于预期','Below forecast'), normal: t('偏差在历史范围内','Within threshold'),
    unavailable: t('当天未通过对账','Day excluded'), insufficient_history: t('同期记录不足','More history needed'), calibrating: t('正在积累历史误差','Calibrating the threshold')
  }[day.status];
  let reason;
  if (day.status === 'unavailable')
    reason = t('这天不参与误差统计，也不作为后续模型的参考日。','This day is excluded from scoring and cannot be a reference for subsequent forecasts.');
  else if (day.status === 'insufficient_history') reason = t('前四个相同星期几至少有一天缺少有效数据，暂停预测和异常判断。','One or more of the four previous matching weekdays has no valid reading. The forecast and flag are unavailable.');
  else if (day.status === 'calibrating') reason = t('已有预测，过去 56 天内还没有 28 个有效误差，暂不判定异常。','A forecast is available. Screening needs 28 valid errors from the previous 56 days.');
  else {
    const exact = n => n.toLocaleString('en-US', {minimumFractionDigits:3,maximumFractionDigits:6});
    const diff = exact(Math.abs(day.error_kwh)), limit = exact(day.limit_kwh);
    reason = t(`实际与预测相差 <b>${diff} kWh</b>，${flagged(day)?'超过':'未超过'}当日阈值 ${limit} kWh。`,
      `The absolute error of <b>${diff} kWh</b> ${flagged(day)?'exceeds':'is within'} the daily threshold of ${limit} kWh.`);
  }
  const points = [28,21,14,7].map(lag => days[chosen-lag]);
  const estimated = sum(day.estimated);
  let quality = estimated ? t(`有 ${estimated} 个分钟区间涉及来源插补。`,`${estimated} minute intervals involve an estimate. `) : '';
  const imputed = points.filter(d => d && sum(d.estimated)).length;
  if (imputed && day.forecast_kwh != null)
    quality += t(`四个参考日中有 ${imputed} 天涉及插补。`, `${imputed} of the four reference days include estimates. `);
  if (day.limit_kwh === 0 && flagged(day))
    quality += t('历史阈值为零，微小偏差也会触发标记。建议先核对历史读数。',
      'The historical threshold is zero. Even a small deviation can trigger a flag. Check past readings first. ');
  const change = day.week_change;
  let inspect = '';
  if (change && change.delta_kwh !== 0) {
    const total = signed(change.daily_delta_kwh), delta = signed(change.delta_kwh);
    const range = windowLabel(change.hour);
    inspect = t(`与上周同一天相比，全天变化 ${total} kWh。差异最大的时段是 ${range}，变化 ${delta} kWh。`,
      `Compared with last week, daily imports changed by ${total} kWh. The largest hourly difference was ${delta} kWh at ${range} UTC.`);
    if (change.uses_estimates) inspect += t('该时段涉及插补。',' This comparison includes estimates.');
  }
  $('why').innerHTML = `
    <div class="spread"><h2>${headline}</h2>${badge(day)}</div>
    <p>${reason}</p>
    ${quality || inspect ? `<p class="hint">${quality}${inspect}</p>` : ''}
    <details id="basis"><summary>${t('预测依据','Forecast inputs')} · ${day.forecast_kwh == null ? t('缺少历史','Incomplete') : t('截至 ','As of ')+day.forecast_as_of}</summary>
      <p class="muted">${basisText(day, auto)}${points.some(d=>d && sum(d.estimated)) ? t(' * 涉及插补',' * Includes estimates') : ''}</p>
      ${points.map(d=>`<div class="spread source-row"><span>${d?.date_utc || t('记录范围外','Outside date range')}${d && sum(d.estimated) ? ' *' : ''}</span>
      <b>${fmt(d?.actual_kwh)} kWh</b></div>`).join('')}
    </details>`;
}

function windowLength() {
  return $('span').value === 'all' ? days.length : Math.min(Number($('span').value), days.length);
}
function drawCurves() {
  if (!data || shifting || $('meterArticle').hidden) return;
  const rows = days.slice(start, start + windowLength());
  const day = days[chosen], weekAgo = days[chosen-7];
  $('period').textContent = rows[0].date_utc+' — '+rows.at(-1).date_utc;
  $('reference').textContent = $('compare').selectedOptions[0].text;
  $('gapKey').hidden = !rows.some(d=>d.status==='unavailable');
  $('older').disabled = start === 0;
  $('newer').disabled = start + rows.length === days.length;
  dailyCurve($('trend'), rows, $('compare').value, chosen-start, i=>choose(start+i), $('reference').textContent);
  if (day.hours) hourlyCurve($('hourly'), day, weekAgo);
}

function syncSelection(day) {
  // A late meter response must not rewrite a different plant's URL.
  const replayState = {forecast: auto ? 'auto' : 'baseline', site: data.site, date: day.date_utc};
  if (shifting) replayState.view = 'shift';
  if (shifting && planner.preset) replayState.scenario = planner.preset;
  if (inWorkspace) {
    window.dispatchEvent(new CustomEvent('opsd-selection', {detail: replayState}));
  } else {
    const url = new URL(location.href);
    if (shifting) url.searchParams.set('view', 'shift');
    else url.searchParams.delete('view');
    if (replayState.scenario) url.searchParams.set('scenario', replayState.scenario);
    else url.searchParams.delete('scenario');
    url.searchParams.set('mode', replayState.forecast);
    url.searchParams.set('site', replayState.site);
    url.searchParams.set('date', replayState.date);
    history.replaceState(null, '', url);
    if ($('multiPlant')) {
      const query = new URLSearchParams({pillar: 'replay', ...replayState});
      if (params.get('lang') === 'en') query.set('lang', 'en');
      $('multiPlant').href = '/opsd/?' + query;
    }
  }
  return replayState;
}

function choose(index, recenter=false) {
  if (!data || !Number.isInteger(index) || index < 0 || index >= days.length) return;
  chosen = index;
  $('loadState').hidden = true;
  const day = days[chosen], count = windowLength();
  if (recenter || !(chosen >= start && chosen < start+count))
    start = Math.max(0, Math.min(days.length-count, chosen-Math.floor(count/2)));
  const replayState = syncSelection(day);
  $('date').value = $('hourDate').textContent = day.date_utc;
  $('prevDay').disabled = chosen === 0;
  $('nextDay').disabled = chosen === days.length-1;
  markChoice();
  const selectionInfo = selection(data, day, auto);
  $('policyTitle').textContent = selectionInfo.title;
  $('issuePanel').innerHTML = selectionInfo.detail;
  $('attribution').hidden = !day.attribution;
  $('attribution').innerHTML = evidencePanel(day);
  const numbers = [
    [t('实际购电','Imported'),fmt(day.actual_kwh)], [auto ? t('自动预测','Auto forecast') : t('四周预测','Forecast'),fmt(day.forecast_kwh)],
    [t('预测偏差','Forecast error'),signed(day.error_kwh)], [t('上周同期','Last week'),fmt(day.last_week_kwh)]
  ];
  $('numbers').innerHTML = numbers.map(([label, value], i) =>
    `<div class="${i===2 ? day.status : ''}"><span>${label}</span><b>${value}</b><small>kWh</small></div>`
  ).join('');
  $('hourDetail').hidden = !day.hours;
  $('noHours').hidden = !!day.hours;
  if (day.hours) {
    const ref = days[chosen-7];
    $('prior').textContent = ref?.hours ? t('上周 ','Last week ')+ref.date_utc : t('无上周同期','No prior week');
    $('estKey').hidden = !sum(day.estimated);
    const peak = day.hours.indexOf(Math.max(...day.hours));
    const block = day.attribution?.window;
    $('hourNote').textContent = t('最高时段','Peak')+' '+windowLabel(peak)+' UTC · '+fmt(day.hours[peak])+' kWh'
      + (block ? t(' · 虚线框为核查时段 ', ' · Outlined window ')+hh(block.start_hour)+'–'+hh(block.end_hour)+' UTC' : '');
  } else {
    $('noHours').textContent = invalidReason(day);
    $('hourly').replaceChildren();
    $('hourly').nextElementSibling.textContent = '';
  }
  explanation(day);
  $('viewAnalysis').setAttribute('aria-pressed', String(!shifting));
  $('viewShift').setAttribute('aria-pressed', String(shifting));
  $('readingPanel').hidden = $('meterEvidence').hidden = shifting;
  $('shiftPanel').hidden = !shifting;
  if (shifting) planner.show(replayState, day);
  else {
    planner.clear();
    drawCurves();
  }
}

function pageBy(sign) {
  const count = windowLength(), offset = chosen-start;
  start = Math.max(0, Math.min(days.length-count, start+sign*count));
  choose(start+offset);
}

function download() {
  const cols = ['date_utc','actual_kwh','forecast_as_of','forecast_kwh','last_week_kwh','error_kwh','limit_kwh','status'];
  const flags = ['missing_intervals','counter_drops','spikes'];
  const extra = ['mode','model','evaluated','median4_kwh','weighted4_kwh','ridge_kwh','attribution',
    'prior_grid_delta_kwh','reference_gap_kwh','start_hour_utc','end_hour_utc','grid_window_delta_kwh',
    'meter_lead','channel_window_delta_kwh','matching_hours'];
  const csv = [['meter', ...cols,'estimated_intervals',...flags,...extra].join(','),
    ...days.map(d=>{
      const a = d.attribution, w = a?.window, lead = a?.channels?.lead;
      return [data.meter, ...cols.map(key=>d[key]),sum(d.estimated),...flags.map(k=>d.quality[k]),
        auto?'auto':'baseline',auto?d.auto.model:'median4',d.auto.evaluated,d.median4,d.weighted4,d.ridge,
        a?.reason,a?.grid_delta_kwh,a?.reference_gap_kwh,w?.start_hour,w?.end_hour,w?.delta_kwh,
        lead?.meter,lead?.delta_kwh,lead?.matching_hours].join(',');
    })];
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\ufeff'+csv.join('\r\n')], {type:'text/csv;charset=utf-8'}));
  link.download = 'OPSD-'+data.meter+(auto?'-auto':'')+'-UTC.csv';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),2000);
}

function setPolicy(date) {
  $('modeAuto').setAttribute('aria-pressed',String(auto));
  $('modeBaseline').setAttribute('aria-pressed',String(!auto));
  $('compare').value = 'forecast_kwh';
  $('issuePanel').hidden = true;
  $('showIssue').setAttribute('aria-expanded','false');
  days = data.days.map(d=>({
    ...d, ...d.auto.predictions,
    ...(auto ? d.auto : {})
  }));
  registry = new Map(days.map((d,i)=>[d.date_utc,i]));
  list();
  overview();
  const first = $('cases').querySelector('[data-day]');
  // Prefer a scored flag with real inputs when the URL has no selected date.
  const selected = auto && Array.from($('cases').children)
    .find(button=>days[button.dataset.day]?.auto.evaluated);
  const fallback = selected || first;
  choose(registry.get(date) ?? (fallback ? Number(fallback.dataset.day) : days.length-1),true);
  const current = $('cases').querySelector('[aria-current="date"]');
  if (current) $('cases').scrollTop = Math.max(0, current.offsetTop - $('cases').offsetTop - 8);
}

async function load(site, date) {
  const ticket = ++generation;
  taskDesk?.close();
  planner.clear(ticket === 1 && shifting ? params.get('scenario') : null);
  data = days = null;
  expand(false);
  $('kind').value = 'flags';
  $('order').value = 'delta';
  $('meterArticle').hidden = true;
  $('extent').textContent = $('caseCount').textContent = '';
  $('cases').replaceChildren();
  $('loadState').hidden = false;
  $('loadState').textContent = t('正在读取公开电表…','Loading public meters…');
  $('meterBody').scrollTop = 0;
  try {
    if (!sites.includes(site)) throw new Error(t('这个工厂不在公开数据中，请重新选择。','Unknown public site. Select another site.'));
    let result = cache.get(site);
    if (!result) {
      const response = await fetch(document.body.hasAttribute('data-static') ? './'+site+'.json' : '/api/v2/decisions/opsd/'+site);
      if (!response.ok) throw new Error(t('无法读取公开电表。请检查项目中的 OPSD 小时数据文件。','Meter data unavailable. Check the OPSD snapshot and try again.'));
      result = await response.json();
      if (result.site !== site || !result.days?.length || !result.backtest || !result.days[0].auto)
        throw new Error(t('电表或回测数据不匹配，请重新读取。','Unexpected meter or backtest data. Try reloading.'));
      cache.set(site,result);
    }
    if (ticket !== generation) return;
    data = result;
    const source = data.days;
    $('site').value = site;
    $('code').textContent = data.meter;
    $('title').textContent = t('工厂 ','Site ')+site.slice(-1)+t(' · 电网购电',' · Grid imports');
    $('extent').textContent = source[0].date_utc+t(' 至 ',' – ')+source.at(-1).date_utc;
    $('date').min = source[0].date_utc;
    $('date').max = source.at(-1).date_utc;
    $('loadState').hidden = true;
    $('meterArticle').hidden = false;
    setPolicy(date);
    const task = /^#task-([0-9a-f]{32})$/.exec(location.hash);
    if (task && ticket === 1 && live && !inWorkspace && params.get('site') === site) {
      // Consume once. Switching sites must never carry a task over to another meter.
      history.replaceState(history.state, '', location.pathname + location.search);
      openTasks(null, task[1]);
    }
    if (date && !registry.has(date)) {
      $('loadState').hidden = false;
      $('loadState').textContent = t('指定日期不在这块表的记录内，已显示可用日期。','The requested date is outside this record. Showing an available day.');
    }
  } catch (error) {
    if (ticket !== generation) return;
    data = null;
    $('meterArticle').hidden = true;
    $('loadState').hidden = false;
    $('loadState').innerHTML = `<span role="alert">${esc(error.message)}</span> <button class="secondary">${t('重新读取','Retry')}</button>`;
    $('loadState').querySelector('button').onclick = () => load($('site').value || sites[0], date);
  }
}

$('showIssue').onclick = () => {
  $('issuePanel').hidden = !$('issuePanel').hidden;
  $('showIssue').setAttribute('aria-expanded', String(!$('issuePanel').hidden));
};
export function selectForecast(forecast) {
  const value = forecast === 'auto';
  if (auto === value) return;
  auto = value;
  if (data) setPolicy(days[chosen].date_utc);
}
$('modeAuto').onclick = () => selectForecast('auto');
$('modeBaseline').onclick = () => selectForecast('baseline');
$('site').onchange = () => load($('site').value);
$('kind').onchange = $('order').onchange = () => {
  if (!data) return;
  list();
  expand(true);
};
$('openCases').onclick = () => expand(!$('meterRail').classList.contains('show-cases'));
$('cases').onclick = event => {
  const button = event.target.closest('[data-day]');
  if (!button) return;
  choose(Number(button.dataset.day));
  expand(false);
  $('meterBody').scrollTop = 0;
  if (matchMedia('(max-width:880px)').matches) $('meterBody').focus({preventScroll:true});
};
$('date').onchange = () => {
  const index = registry.get($('date').value);
  if (index == null) $('date').value = days[chosen].date_utc;
  else choose(index);
};
$('prevDay').onclick = () => choose(chosen-1);
$('nextDay').onclick = () => choose(chosen+1);
$('compare').onchange = drawCurves;
$('span').onchange = () => choose(chosen,true);
$('older').onclick = () => pageBy(-1);
$('newer').onclick = () => pageBy(1);
$('csv').onclick = download;
let lastWidth = 0;
new ResizeObserver(([entry]) => {
  const width = Math.floor(entry.contentRect.width);
  if (width && width !== lastWidth) {
    lastWidth = width;
    drawCurves();
  }
}).observe($('trend'));
const site = params.get('site') || sites[0];
$('site').value = site;
load(site, params.get('date'));

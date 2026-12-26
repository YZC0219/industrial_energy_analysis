// Pure presentation. All forecast values, evidence windows and decisions come from Python.
import {t, hh} from './locale.js';
import {num, esc} from './evidence.js';

export const models = {
  median4: t('四周中位数', '4-week median'),
  last_week: t('上周同期', 'Last week'),
  weighted4: t('四周加权', 'Weighted mean'),
  ridge: t('岭回归', 'Ridge'),
  auto: t('自动选模', 'Auto')
};
const methods = {
  median4: t('取前四个相同星期几的购电量中位数。', 'Median of the four previous matching weekdays.'),
  last_week: t('使用上周同一天的购电量。', 'Uses the same weekday one week earlier.'),
  weighted4: t('从最近一周到最早一周，权重依次为 40%、30%、20%、10%。', 'Weights from most to least recent are 40%, 30%, 20% and 10%.'),
  ridge: t('岭回归使用前四个相同星期几的读数和星期信息，按周重新训练。', 'Ridge uses the last four matching weekdays and the day of the week. It is refitted every Sunday.')
};
const value = x => num(x, 3);
const delta = x => num(x, 3, true);
const heading = (zh, en) => `<th scope="col">${t(zh,en)}</th>`;
const dateRange = (a,b) => `${esc(a)} – ${esc(b)}`;
const safePercent = n => n == null ? '—' : num(n,2)+'%';

export function basisText(day, auto) {
  return methods[auto ? day.auto.model : 'median4'];
}

export function selection(data, day, auto) {
  const {as_of, model, predictions, evaluated} = day.auto;
  const {summary, issues} = data.backtest;
  const issue = issues[as_of];
  const n = issue.validation_days;
  const active = auto ? model : 'median4';
  const label = issue.ready
    ? t(`本周用${models[model]} · 对比 ${n} 天`, `${models[model]} · ${n} days compared`)
    : t(`暂用四周中位数 · ${n}/${summary.minimum_days} 天`, `4-week default · ${n}/${summary.minimum_days} days`);
  const title = auto ? label : t('固定使用四周中位数', 'Fixed 4-week median');
  const fit = t(`过去 ${summary.training_window_days} 天内有 ${issue.train_days} 天可训练岭回归。`,
                `${issue.train_days} training days available for ridge in the previous ${summary.training_window_days} days.`);
  const story = issue.ready
    ? t(`每周日结束时，按本厂此前 ${summary.window_days} 天内相同日期的平均绝对误差（MAE）选出${models[model]}。整周保持同一选择。`,
        `On Sunday, ${models[model]} had the lowest mean absolute error (MAE) on common dates in this site's prior ${summary.window_days} days. The choice holds for one week.`)
    : t(`四种模型共同可比的日期还不足 ${summary.minimum_days} 天，暂用四周中位数。`,
        `Until all four models have ${summary.minimum_days} comparable days, the default is the 4-week median.`);
  const scope = evaluated ? t('这天计入回测。','Included in the backtest.') :
    t('这天未计入回测。','Excluded from the backtest.');
  return {
    title,
    detail: `<h3>${t('本周选模依据','Weekly selection')} · ${dateRange(issue.window_start, as_of)} UTC</h3>
      <p>${story} ${fit}</p>
      <table class="score-table" id="issueTable">
        <thead><tr>${heading('模型','Model')}${heading('历史 MAE','Prior MAE')}${heading('当日预测','Forecast')}</tr></thead>
        <tbody>${Object.keys(predictions).map(k=>`<tr class="${k===active?'active-score':''}">
          <th scope="row">${models[k]}${k===active?`<small>${t('使用中','In use')}</small>`:''}</th>
          <td>${value(issue.mae_kwh[k])}</td><td>${value(predictions[k])}</td></tr>`).join('')}</tbody>
      </table>
      <p class="muted">${t('单位为 kWh。仅用周日结束时已知的读数。所有模型都要有完整的四周记录才能用于自动预测。','All values in kWh. Only readings through Sunday are used. Automatic forecasts require four complete reference days.')} ${scope}</p>`
  };
}

export function backtestPanel(summary) {
  const keys = ['auto','median4','last_week','weighted4','ridge'];
  const peak = Math.max(.001,...keys.map(k=>summary.metrics[k].mae_kwh));
  const change = summary.auto_mae_change_pct;
  const best = models[summary.best_fixed];
  const comparison = change == null ? '' : t(
    `按周选模的 MAE 比四周基准${change>0?'高':'低'} ${safePercent(Math.abs(change))}。`,
    `Weekly selection had ${safePercent(Math.abs(change))} ${change>0?'higher':'lower'} MAE than the 4-week median.`
  );
  const finding = best ? t(`四种固定模型中，${best}的平均绝对误差最小。`,
    `${best} had the lowest MAE among the four fixed models. `) : '';
  const rows = keys.map(k=>{
    const score = summary.metrics[k];
    const width = 100 * score.mae_kwh / peak;
    return `<tr class="${k==='auto'?'active-score':''}">
      <th scope="row">${models[k]}</th>
      <td><span class="score-bar"><svg viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">
        <rect x="0" y="0" width="${width}" height="8" rx="3"/></svg>${value(score.mae_kwh)}</span></td>
      <td>${safePercent(score.wape_pct)}</td><td>${summary.selection_days[k] ?? '—'}</td></tr>`;
  }).join('');
  return `<p>${t(`只比较同样的 ${summary.scored_days} 天。剔除选模准备期、缺测和当天或四个参考日涉及插补的日期。误差越小越好。`,
    `Compared on the same ${summary.scored_days} days. Warm-up, gaps and estimates on the target or any reference day are excluded. Lower error is better.`)}</p>
    <p id="scoreFinding"><strong>${finding}</strong>${comparison}</p>
    <table class="score-table" id="scores">
      <thead><tr>${heading('模型','Model')}${heading('MAE (kWh)','MAE (kWh)')}${heading('WAPE','WAPE')}${heading('入选天数','Days used')}</tr></thead>
      <tbody>${rows}</tbody>
    </table>
    <p class="muted">${t('MAE 是每日绝对误差的平均值。WAPE 是绝对误差之和除以实际购电总量。入选天数只统计回测日期。','MAE is mean absolute error. WAPE divides total absolute error by total actual imports. Days used counts only the scored dates.')}</p>`;
}

function channelLabel(name) {
  const fixed = {
    pv:t('光伏发电','Solar'), pv_1:t('光伏 1','Solar 1'), pv_2:t('光伏 2','Solar 2'),
    pv_roof:t('屋顶光伏','Roof solar'), pv_facade:t('幕墙光伏','Façade solar'),
    storage_charge:t('电池充电','Charging'), storage_decharge:t('电池放电','Discharge'),
    ev:t('汽车充电','EV charging'), compressor:t('压缩机','Compressor'), ventilation:t('通风','Ventilation'),
    cooling_aggregate:t('制冷机组','Cooling unit'), cooling_pumps:t('冷却泵','Cooling pumps'),
    area_offices:t('办公室','Offices'), dishwasher:t('洗碗机','Dishwasher'), refrigerator:t('冰箱','Refrigerator')
  };
  if (name.startsWith('machine_')) return t('设备 ','Machine ')+esc(name.slice(-1));
  if (name.startsWith('area_room_')) return t('房间 ','Room ')+esc(name.slice(-1));
  return fixed[name] || esc(name);
}

function checkNext(channel) {
  if (channel.startsWith('pv')) return t('核对光伏自用量、上网量和逆变器记录。','Check solar self-consumption, exports and inverter logs.');
  if (channel.startsWith('storage')) return t('核对储能充放电计划和运行记录。','Check the battery schedule and operating logs.');
  return t(`核对${channelLabel(channel)}的运行记录和当班安排。`,
           `Check operating hours and shift records for ${channelLabel(channel).toLowerCase()}.`);
}

function hourlyEvidence(block, lead) {
  return `<table class="score-table" id="hourlyEvidence">
    <thead><tr>${heading('时段','Time')}${heading('购电变化','Grid Δ')}${heading('分表变化','Meter Δ')}${heading('吻合','Match')}</tr></thead>
    <tbody>${block.hourly_delta_kwh.map((v,i)=>`<tr>
      <th scope="row">${hh(block.start_hour+i)}</th><td>${delta(v)}</td>
      <td>${delta(lead.hourly_delta_kwh[i])}</td><td>${lead.aligned[i] ? t('是','Yes') : t('否','No')}</td>
    </tr>`).join('')}</tbody></table>
    <p class="muted">${t('按 UTC 小时起点列出相对上周的电量变化，单位为 kWh。','Hour start in UTC. Values show changes from the previous week in kWh.')}</p>`;
}

function channelEvidence(detail) {
  const block = detail.window, checks = detail.channels;
  const lead = checks?.lead;
  const headings = {
    no_pair: t('缺少上周同期读数','Last week is missing'),
    zero_limit: t('历史阈值为零','Zero threshold'),
    estimates: t('先核对插补读数','Check estimated readings first'),
    reference: t('先核对预测参照','Check the forecast reference'),
    missing_context: t('分表暂时不可用','Other meters unavailable'),
    grid_only: t('分表未找到对应变化','Grid change without a matching meter')
  };
  const prompts = {
    no_pair: t('无法按小时比较，先核对两天的总表记录。','An hourly comparison requires both days of grid readings.'),
    zero_limit:t('微小差异也会触发标记，先检查过去几周的读数。','Even small differences can trigger a flag. Check previous weeks first.'),
    estimates:t('当日或参考日涉及来源插补，暂不关联设备。可展开下方预测依据核对日期。','The date or a reference day includes estimates. Review the inputs below before drawing conclusions.'),
    reference:t('预测值与上周读数相差较大。建议先核对前四周的用电水平和班次变化。','The reference gap dominates or the change from last week runs counter to the error. Check prior weeks and shifts.'),
    missing_context:t('购电总表仍可查阅。请检查公开分表文件。','Grid imports are still available. Check the public meter file.'),
    grid_only:t('没有分表同时满足整日方向和时段变化条件，建议核对排班和生产记录。','No meter matched both the daily and hourly pattern. Check shift and production records.')
  };
  const title = lead ? t(`优先核查${channelLabel(lead.channel)}`, `Check ${channelLabel(lead.channel).toLowerCase()}`) : headings[detail.reason];
  const note = lead ? t(`${lead.matching_hours===3?'连续 3 小时':'3 小时中有 2 小时'}，总表和分表${lead.inverse?'一升一降':block.delta_kwh>0?'均高于上周':'均低于上周'}。`,
     `The two meters moved in ${lead.inverse?'opposite directions':'the same direction'} for ${lead.matching_hours===3?'all 3':'2 of 3'} hours. `)
     + checkNext(lead.channel) : prompts[detail.reason];
  const period = block ? `${hh(block.start_hour)}–${hh(block.end_hour)} UTC` : '';
  const row = (label, v) => `<tr><th scope="row">${label}</th><td>${value(v.prior_kwh)}</td><td>${value(v.today_kwh)}</td><td>${delta(v.delta_kwh)}</td></tr>`;
  const table = block ? `<table class="score-table" id="evidenceTable">
    <thead><tr>${heading('电量 (kWh)','kWh')}${heading('上周','Prior')}${heading('当日','Selected')}${heading('变化','Change')}</tr></thead>
    <tbody>${row(t('购电','Grid'),block)}${lead?row(channelLabel(lead.channel),lead):''}</tbody>
  </table>` : '';
  return `<div class="lead">
    <div class="spread"><h3>${title}</h3><span class="muted">${period}</span></div>
    ${table}<p>${note}</p>
    ${checks ? `<details><summary>${t('分表核查记录','Meter checks')} · ${checks.checked} ${t('块可比','comparable')}</summary>
      ${lead ? `<code>${esc(lead.meter)}</code>${hourlyEvidence(block,lead)}
      <p>${t('分表全天较上周变化','Meter change over the full day')} ${delta(lead.daily_delta_kwh)} kWh${t('。','.')}</p>`:''}
      <p>${t(`排除 ${checks.estimated} 块涉及插补、${checks.missing} 块记录不完整的分表。检查总表变化最集中的连续 3 小时。至少 2 小时方向符合预期，且重合量达到该方向购电变化的 10%。光伏和放电按反方向核对。`,
        `Excluded ${checks.estimated} meters with estimates and ${checks.missing} incomplete pairs. A lead requires two aligned hours in the strongest 3-hour window and at least 10% overlap in the direction of the grid change. Solar and discharge are checked in reverse.`)}</p>
      <p>${t('分表变化只提供排查线索，不作为已确认的故障或节能量。','A matching meter is a lead. Site records are needed to confirm a cause or savings.')}</p>
    </details>` : ''}
  </div>`;
}

export function evidencePanel(day) {
  const a = day.attribution;
  if (!a) return '';
  const contribution = (title,x) => `<div><span>${title}</span><b>${delta(x)}</b></div>`;
  return `<div class="breakdown">
    <h2>${t('异常归因','Why this day stands out')} <small>kWh</small></h2>
    ${a.prior_date ? `<p class="muted">${t('上周同期','One week earlier')} · ${esc(a.prior_date)}</p>
    ${contribution(t('当日购电 − 上周同期','Actual − last week'), a.grid_delta_kwh)}
    ${contribution(t('上周同期 − 预测','Last week − forecast'), a.reference_gap_kwh)}
    ${contribution(t('当日预测偏差','Daily forecast error'), day.error_kwh)}` : ''}
  </div>${channelEvidence(a)}`;
}

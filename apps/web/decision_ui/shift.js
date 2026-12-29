// Public pages read precomputed scenarios on demand. Local estimates use the identical Python planner.
import {t} from './locale.js';
import {periodPanel} from './period_view.js';
import {priorityPanel} from './priority.js';
import {renderPlan} from './shift_view.js';

export const live = !document.body.hasAttribute('data-static') || document.body.hasAttribute('data-live-plans');
const presets = {
  5: {flex_pct:5}, 10: {flex_pct:10}, 20: {flex_pct:20},
  reserve: {flex_pct:10, reserve:true},
  idle: {flex_pct:10, idle_kw:1, idle_start:18, idle_end:21}
};
const messages = {
  missing_history: t('这一天缺少前四周同一星期几的完整读数。','Four complete matching weekdays are required.'),
  estimated_history: t('参考日含插补读数，换一天再试。','A reference day has estimated readings. Try another date.'),
  empty_profile: t('四个参考日购电量均为零，无法分配当天的预测量。','All reference days have zero imports. There is no shape for a positive forecast.'),
  missing_prices: t('这一天没有完整的 24 小时参考价。','A full set of 24 reference prices is unavailable.') +
    (live ? t('可以在自定义里填入完整电价。',' Enter all 24 rates under Custom.') : ''),
  infeasible_limit: t('现有时段内无法满足功率上限。请放宽上限或调整可调比例。','The cap is infeasible within these windows. Raise it or change flexibility.'),
  idle_exceeds_history: t('可停功率高于参考日的最低负荷。请调低功率或缩短停机时段。','Idle load exceeds the minimum on a reference day. Reduce it or shorten the window.'),
  idle_exceeds_load: t('有时段的预测负荷小于计划停用的功率。请缩短停机时间或调低功率。','The proposed shutdown exceeds the forecast in at least one hour. Shorten it or reduce its power.'),
  invalid_price: t('请按 UTC 0–23 时依次填写 24 个电价，每个值在 0–1000 之间，最多四位小数。','Enter 24 prices in UTC order, 0–1000 each, with up to four decimals.'),
  invalid_limits: t('请检查输入范围。停机时段必须在同一天内，结束时间晚于开始时间。','Check the limits. The shutdown must end after it starts, within one UTC day.'),
  denied: t('当前账号没有这块电表的读取权限。','This account cannot access this meter.'),
  unavailable: t('未能读取这天的方案，请重试。','Could not load this plan. Please retry.')
};
const archives = new Map();

async function readPlan(context, key, limits, signal) {
  const {site, date, forecast:mode, day} = context;
  const model = mode === 'baseline' ? 'median4' : day.auto.model;
  if (live) {
    const res = await fetch('/api/v2/decisions/opsd/'+site+'/plan', {
      method:'POST', headers:{'Content-Type':'application/json'}, signal,
      body:JSON.stringify({date_utc:date, mode, ...limits})
    });
    if ([401,403].includes(res.status)) throw new Error('denied');
    if (res.status === 422) throw new Error('invalid_limits');
    if (res.status === 409) throw new Error((await res.json()).detail);
    if (!res.ok) throw new Error('unavailable');
    const p = await res.json();
    if (p.site !== site || p.date_utc !== date || p.mode !== mode || p.model !== model ||
        p.forecast_as_of !== day.forecast_as_of || p.forecast_kwh !== day.forecast_kwh)
      throw new Error('unavailable');
    return p;
  }
  const month = date.slice(0,7), keyMonth = site+'.'+month;
  if (!archives.has(keyMonth)) {
    const res = await fetch('./'+keyMonth+'.plans.json', {signal});
    if (!res.ok) throw new Error('unavailable');
    const archive = await res.json();
    if (archive.site !== site || archive.month !== month || archive.price_source !== 'AT_price_day_ahead') throw new Error('unavailable');
    if (archives.size >= 6) archives.delete(archives.keys().next().value);
    archives.set(keyMonth, archive);
  }
  const archive = archives.get(keyMonth);
  const row = archive.days[date];
  if (row?.error) throw new Error(row.error);
  const batch = row[model === 'median4' ? 'baseline' : mode];
  const plan = batch.cases[key];
  if (plan.error) throw new Error(plan.error);
  return {...batch.base, ...plan, limits:archive.presets[key], site, date_utc:date, mode, model,
    forecast_as_of:day.forecast_as_of, forecast_kwh:day.forecast_kwh, hourly_kwh:batch.hourly_kwh,
    price_source:archive.price_source, prices_yuan_per_kwh:row.prices_yuan_per_kwh, replay:row.replay};
}

function editor() {
  return `<form id="shiftForm" hidden>
    <div class="shift-fields">
      <label>${t('可调比例 (%)','Flexible share (%)')}<input type="number" name="flex_pct" min="0" max="100" required value="10"></label>
      <label>${t('分段长度 (h)','Window (h)')}<select name="block_hours">
        ${[3,6,8,12,24].map(n=>`<option ${n===6?'selected':''}>${n}</option>`).join('')}
      </select></label>
      <label>${t('功率上限 (kW)','Power cap (kW)')}<input type="number" name="limit_kw" min="0.000001" max="1000000000" step="0.000001" placeholder="${t('预测峰值','Forecast peak')}"></label>
      <label>${t('可停功率 (kW)','Idle load (kW)')}<input type="number" name="idle_kw" min="0" max="1000000000" step="0.000001" required value="0"></label>
      <label>${t('停机起点 (UTC)','Stop hour (UTC)')}<input type="number" name="idle_start" min="0" max="23" value="18" required></label>
      <label>${t('结束时刻 (UTC)','End hour (UTC)')}<input type="number" name="idle_end" min="1" max="24" value="21" required></label>
    </div>
    <label class="reserve-check"><input type="checkbox" name="reserve"> ${t('按前四周同一时段的负荷留余量','Reserve headroom using the previous four matching weekdays')}</label>
    <p>${t('分段从零点开始。功率上限只能收紧预测峰值。只有确认该时段可停机且无需补产，才填写可停功率。','Windows start at midnight. A cap can only tighten the forecast peak. Enter idle load only if it can be switched off with no catch-up production.')}</p>
    <label>${t('自定义电价 · 元/kWh（可选）','Custom rates · CNY/kWh (optional)')}
      <textarea name="rates" rows="2" maxlength="600" spellcheck="false" placeholder="${t('留空使用参考价，或从表格粘贴 24 个价格','Leave blank for reference rates or paste 24 prices')}"></textarea>
    </label>
    <div class="spread">
      <p>${t('按 UTC 0–23 时排列，用空格、逗号或换行分隔。分派后电价随方案保存。','In UTC order, 00–23. Use spaces, commas or new lines. Assigning a task saves the rates with the plan.')}</p>
      <button class="primary" type="submit">${t('计算方案','Calculate')}</button>
    </div>
  </form>`;
}

function readForm(form) {
  const {rates, reserve, ...inputs} = Object.fromEntries(new FormData(form));
  const limits = Object.fromEntries(Object.entries(inputs).filter(([,v])=>v !== '').map(([k,v])=>[k, Number(v)]));
  limits.reserve = reserve === 'on';
  if (limits.idle_start >= limits.idle_end) throw new Error('invalid_limits');
  if (rates.trim()) {
    const items = rates.trim().replace(/\s*[,，]\s*/g, ',').split(/,|\s+/);
    if (items.length !== 24 || items.some(v=>!/^(?:\d+(?:\.\d{1,4})?|\.\d{1,4})$/.test(v) || Number(v)>1000))
      throw new Error('invalid_price');
    limits.prices_yuan_per_kwh = items.map(Number);
  }
  return limits;
}

export function shiftPlanner(panel, selectDate, syncSelection, assign) {
  panel.innerHTML = `
    <div class="shift-picker" role="group" aria-label="${t('可调负荷假设','Flexibility assumptions')}">
      <b>${t('可调比例','Flexibility')}</b>
      ${Object.keys(presets).map(k=>`<button type="button" data-scenario="${k}">${k==='idle' ?
        t('10% + 停机 1 kW','10% + 1 kW off') : k==='reserve' ? t('10% 留余量','10% buffered') : k+'%'}</button>`).join('')}
      ${live?`<button type="button" data-scenario="custom" aria-controls="shiftForm">${t('自定义','Custom')}</button>`:''}
    </div>
    ${live ? editor() : ''}
    <div id="shiftStatus" role="status"></div>
    <div id="shiftOutput"></div>`;
  const status = panel.querySelector('#shiftStatus'), output = panel.querySelector('#shiftOutput');
  const form = panel.querySelector('form');
  let context, controller, dispose, scenario = '10';

  function cancel() {
    controller?.abort();
    dispose?.();
    dispose = null;
    output.replaceChildren();
    status.replaceChildren();
    output.removeAttribute('aria-busy');
  }
  function clear(initial) {
    cancel();
    context = null;
    scenario = Object.hasOwn(presets,initial) ? initial : '10';
    form?.reset();
  }
  function describe() {
    panel.querySelectorAll('[data-scenario]').forEach(b=>{
      b.setAttribute('aria-pressed', String(b.dataset.scenario === scenario));
    });
    if (form) form.hidden = scenario !== 'custom';
  }
  function choose(selection) {
    scenario = selection.request.custom ? 'custom' : selection.row.key;
    if (scenario === 'custom') {
      for (const [key,value] of Object.entries(selection.row.limits)) {
        if (key==='reserve') form.elements.reserve.checked = value;
        else form.elements[key].value = value ?? '';
      }
      form.elements.rates.value = selection.request.scenario.prices_yuan_per_kwh?.join(' ') || '';
    }
    syncSelection(context.day);
    calculate(selection);
  }
  async function calculate(selection=null) {
    cancel();
    if (!context) return;
    describe();
    controller = new AbortController();
    const {signal} = controller;
    output.setAttribute('aria-busy', 'true');
    status.textContent = t('正在计算方案…','Calculating…');
    try {
      const limits = scenario === 'custom' ? readForm(form) : presets[scenario];
      const result = await readPlan(context, scenario, limits, signal);
      if (signal.aborted) return;
      if (result.hourly_kwh.length !== 24 || result.adjusted_kwh.length !== 24 ||
          result.prices_yuan_per_kwh.length !== 24 ||
          Math.abs(result.hourly_kwh.reduce((a,b)=>a+b,0)-context.day.forecast_kwh)>1e-6)
        throw new Error('unavailable');
      status.replaceChildren();
      dispose = renderPlan(output, result);
      priorityPanel(output, result, {signal,live,custom:scenario==='custom',choose,selection});
      periodPanel(output, result, signal, selectDate, assign);
      if (live && result.can_write && result.plan_token) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'primary';
        button.id = 'opAssign';
        button.setAttribute('aria-haspopup', 'dialog');
        button.textContent = t('分派整改任务','Assign task');
        button.onclick = () => assign(result);
        output.querySelector('.shift-tools').append(button);
      }
    } catch (err) {
      if (signal.aborted) return;
      output.replaceChildren();
      const code = Object.hasOwn(messages,err.message) ? err.message : 'unavailable';
      status.textContent = messages[code];
      const example = ['missing_history','estimated_history','empty_profile','missing_prices'].includes(code);
      if (example || code==='unavailable') {
        const button = document.createElement('button');
        button.textContent = example ? t('查看 2016-11-29','View 2016-11-29') : t('重试','Retry');
        button.onclick = example ? ()=>selectDate('2016-11-29') : ()=>calculate();
        status.append(button);
      }
    } finally {
      if (!signal.aborted) output.removeAttribute('aria-busy');
    }
  }

  panel.querySelectorAll('[data-scenario]').forEach(b=>b.onclick = ()=>{
    scenario = b.dataset.scenario;
    syncSelection(context.day);
    if (scenario !== 'custom') return calculate();
    cancel();
    describe();
    form.elements.flex_pct.focus();
  });
  if (form) {
    form.oninput = () => {
      cancel();
      status.textContent = t('条件已更改，请重新计算。','Inputs changed. Recalculate to see a plan.');
    };
    form.onsubmit = event => {event.preventDefault(); calculate();};
  }
  return {
    clear,
    get preset() { return scenario !== '10' && Object.hasOwn(presets, scenario) ? scenario : null; },
    show(next, day) {
      if (context && (next.site !== context.site || next.date !== context.date)) {
        form?.reset();
        if (scenario === 'custom') scenario = '10';
      }
      context = {...next, day};
      if (scenario === 'custom' && !form.checkValidity()) { cancel(); describe(); return; }
      calculate();
    }
  };
}

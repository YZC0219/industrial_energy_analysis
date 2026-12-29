// A comparison belongs to one live plan context. The parent aborts it on any input change.
import {t} from './locale.js';
import {ranking, termsForm, selectionNote} from './priority_view.js';

const sources = new Map();
const keys = new Set(['5','10','20','reserve','idle','custom','buffered']);

async function read(plan, request, live, signal) {
  if (live) {
    const response = await fetch('/api/v2/decisions/opsd/'+plan.site+'/priorities',{
      method:'POST', headers:{'Content-Type':'application/json'}, signal, body:JSON.stringify(request)
    });
    if ([401,403].includes(response.status)) throw new Error('denied');
    if (response.status===422) throw new Error('invalid');
    if (!response.ok) throw new Error('unavailable');
    return response.json();
  }
  const month = plan.date_utc.slice(0,7), key = plan.site+'.'+month;
  if (!sources.has(key)) {
    const response = await fetch('./'+key+'.priorities.json',{signal});
    if (!response.ok) throw new Error('unavailable');
    const file = await response.json();
    if (signal.aborted || file.site!==plan.site || file.month!==month) throw new Error('unavailable');
    if (sources.size>=6) sources.delete(sources.keys().next().value);
    sources.set(key,file.days);
  }
  const days = sources.get(key)[plan.date_utc];
  return days[plan.mode] ?? (plan.mode==='auto' && plan.model==='median4' ?
    {...days.baseline,mode:'auto'} : null);
}

function matches(data, plan, request, live) {
  return data?.version==='opsd-priority-v1' &&
    ['site','date_utc','mode','model','forecast_kwh','forecast_as_of','price_source'].every(k=>data[k]===plan[k]) &&
    data.prices_yuan_per_kwh.length===24 && data.prices_yuan_per_kwh.every((v,i)=>v===plan.prices_yuan_per_kwh[i]) &&
    data.cost_source===(request.terms && request.terms.costs!=='example'?'entered':'example') && (!live || /^[a-f0-9]{64}$/.test(data.priority_token)) &&
    data.items.length && data.items.every(r=>keys.has(r.key)) &&
    data.items.some(r=>r.saving_yuan===plan.saving_yuan && r.shifted_kwh===plan.shifted_kwh &&
      Object.keys(plan.limits).every(k=>r.limits[k]===plan.limits[k]));
}

function readTerms(form) {
  const values = new FormData(form);
  const number = k => !values.has(k) || values.get(k)==='' ? null : Number(values.get(k));
  const costs = {};
  for (const group of form.querySelectorAll('[data-cost]')) {
    const k = group.dataset.cost;
    costs[k] = {upfront_yuan:number(k+'_upfront_yuan'),per_run_yuan:number(k+'_per_run_yuan'),
      confirm_idle:values.has(k+'_confirm_idle')};
  }
  return {runs:number('runs'), max_payback_runs:number('max_payback_runs'), runs_per_month:number('runs_per_month'),
    max_review_hours:number('max_review_hours'), costs:values.has('example')?'example':costs};
}

export function priorityPanel(root, plan, {signal,live,custom,choose,selection}) {
  const box = document.createElement('details');
  box.id = 'shiftPriority';
  box.innerHTML = `<summary><b>${t('方案优先级','Plan priorities')}</b>
    <span id="priorityHint"></span></summary>
    <div id="priorityStatus" role="status"></div><div id="priorityBody"></div>`;
  root.querySelector('.shift-totals').after(box);
  const hint = box.querySelector('#priorityHint'), status = box.querySelector('#priorityStatus');
  const body = box.querySelector('#priorityBody');
  const scenario = {date_utc:plan.date_utc,mode:plan.mode};
  if (custom) Object.assign(scenario,plan.limits);
  if (plan.price_source==='custom') scenario.prices_yuan_per_kwh = plan.prices_yuan_per_kwh;
  let request = selection?.request || {scenario,custom};
  let data, pending = false;
  function unlink() {
    delete plan.priority;
    delete plan.prioritySnapshot;
    hint.textContent = t('比较收益、成本、风险和回收期','Compare savings, costs, risk and payback');
  }
  function paint() {
    body.innerHTML = ranking(data, live);
    for (const b of body.querySelectorAll('[data-use-option]')) {
      b.onclick = ()=>choose({request,data,row:data.items.find(r=>r.key===b.dataset.useOption)});
    }
    if (live) body.querySelector('#priorityEdit').onclick = edit;
  }
  function edit() {
    const saved = {priority:plan.priority, prioritySnapshot:plan.prioritySnapshot, hint:hint.textContent};
    unlink();
    body.innerHTML = termsForm(data);
    const form = body.querySelector('form');
    const exampleCost = form.elements.example;
    const costFields = body.querySelector('#priorityCosts');
    exampleCost.onchange = ()=>{
      costFields.hidden = exampleCost.checked;
      costFields.querySelectorAll('input').forEach(el=>el.disabled = exampleCost.checked);
    };
    exampleCost.onchange();
    form.elements.runs.focus();
    form.onsubmit = event=>{
      event.preventDefault();
      load({...request,terms:readTerms(form)});
    };
    body.querySelector('#priorityCancel').onclick = ()=>{
      status.replaceChildren();
      if (saved.priority) {
        plan.priority = saved.priority;
        plan.prioritySnapshot = saved.prioritySnapshot;
      }
      hint.textContent = saved.hint;
      paint();
      body.querySelector('#priorityEdit').focus();
    };
    const example = body.querySelector('#priorityExample');
    if (example) example.onclick = ()=>load({...request,terms:null});
  }
  async function load(next) {
    if (pending || signal.aborted) return;
    pending = true;
    const submitted = !!body.querySelector('form') || !!status.querySelector('button');
    body.inert = true;
    status.textContent = t('正在比较方案…','Comparing plans…');
    try {
      const response = await read(plan, next, live, signal);
      if (signal.aborted) return;
      if (!matches(response,plan,next,live)) throw new Error('unavailable');
      data = response;
      request = next;
      status.replaceChildren();
      paint();
      if (box.open && submitted) {
        box.querySelector('summary').focus({preventScroll:true});
        box.querySelector('summary').scrollIntoView({block:'nearest'});
      }
    } catch (error) {
      if (signal.aborted) return;
      status.textContent = error.message==='denied' ? t('没有这块电表的读取权限。','No access to this meter.') :
        error.message==='invalid' ? t('请核对成本和条件，金额最多填两位小数。','Check the limits and enter costs to at most two decimals.') :
          t('暂时无法核对排序，当前逐时方案仍可查看。','Comparison unavailable. The hourly plan is still available.');
      if (!data) {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.textContent = t('重试','Retry');
        retry.onclick = ()=>load(next);
        status.append(retry);
      }
    } finally {
      body.inert = false;
      pending = false;
    }
  }
  unlink();
  box.ontoggle = ()=>{if (box.open && !data) load(request);};
  if (!selection && new URLSearchParams(location.search).get('priority')==='1') box.open = true;
  if (selection) {
    const {row} = selection;
    const valid = matches(selection.data,plan,request,live) &&
      row.saving_yuan===plan.saving_yuan && Object.keys(plan.limits).every(k=>row.limits[k]===plan.limits[k]);
    if (!valid) {
      hint.textContent = t('方案条件已改变，请重新比较。','Inputs changed. Compare again.');
      request = {scenario,custom};
      return;
    }
    data = selection.data;
    if (row.rank && live && plan.can_write) {
      plan.priority = {request, key:row.key, priority_token:data.priority_token};
      plan.prioritySnapshot = {...data,selected:row.key};
    }
    hint.textContent = selectionNote(data,row,!!plan.priority);
    paint();
    box.querySelector('summary').focus({preventScroll:true});
    box.scrollIntoView({block:'nearest'});
  }
}

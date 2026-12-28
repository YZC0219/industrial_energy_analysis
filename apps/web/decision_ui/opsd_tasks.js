// Loaded on demand by the local decision platform. No browser storage or public writes.
import {t} from './locale.js';
import {comparisonCurve} from './curves.js';
import {assignForm, actionForm, comparison, taskDetail, taskList} from './task_view.js';

const messages = {
  forbidden:t('当前账号不能执行此操作。','Your account cannot perform this action.'),
  unavailable:t('台账暂时无法访问。请重新打开并检查最新记录。','Ledger unavailable. Reopen it to check the latest record.'),
  changed_plan:t('方案或数据已改变，关闭台账并重新计算。','The plan or its inputs changed. Close this window and recalculate.'),
  changed_review:t('读数已变化，请重新预览。','Readings changed. Preview the comparison again.'),
  conflict:t('任务已更新，请返回台账刷新。','The task changed. Return to the list to refresh.'),
  invalid_csv:t('请使用本表的 UTF-8 CSV 模板，填满 24 行，保留表头。','Use the UTF-8 template with its header and 24 hourly rows.'),
  invalid_meter_date:t('日期须为已结束的 UTC 日，格式 YYYY-MM-DD。','Choose a completed UTC date in YYYY-MM-DD format.'),
  wrong_meter:t('文件中的工厂或电表不一致。请下载当前电表的模板。','Site or meter mismatch. Download the template for this meter.'),
  mixed_intervals:t('只能上传同一天 0 至 23 时的读数，每小时一行。','Enter hours 0–23 once each on a single UTC day.'),
  invalid_measurement:t('核对购电量和电价。电量最多六位小数，电价最多四位，均不能为负。','Check non-negative kWh (up to six decimals) and rates (up to four).'),
  unmeasured:t('只能核验实测值，质量列须为 measured。','Use only observed values marked measured.'),
  wrong_weekday:t('请选与基准日相同的星期几。','Use the same day of the week as the baseline.'),
  changeover_in_window:t('整改后的读数须晚于实施日。','The observation must follow the implementation date.'),
  early_due:t('截止日期须晚于基准日。','The due date must follow the baseline.'),
  bad_implementation:t('实施日须在基准日之后，且不能晚于今天。','Use a date after the baseline, no later than today.'),
  no_pair:t('该日缺少完整实测数据，请换一天演练。','Choose a different day with complete readings.'),
  already_assigned:t('这个基准日已有同类任务，请查看台账。','This baseline already has a task of this type. Check the list.'),
  review_day_used:t('这一天已计入另一项任务。请更换核验日，或只保留对比。','This day was already credited. Choose a different date or keep only the comparison.'),
  invalid:t('请检查填写内容，必填项不能只含空格。','Check the required fields. Blank entries are invalid.')
};

let current;
export function close() { current?.close(); }

async function readEvidence(data) {
  const file = data.get('meterFile');
  if (!file?.size || file.size > 32768) throw new Error('invalid_csv');
  return {source:data.get('source'), csv:await file.text()};
}

function toggle(node, visible) {
  node.hidden = !visible;
  node.querySelectorAll('input,select,textarea,button').forEach(el=>el.disabled = !visible);
}

export function open(site, meter, plan) {
  close();
  const dialog = document.createElement('dialog');
  current = dialog;
  dialog.id = 'opDesk';
  dialog.setAttribute('aria-labelledby','opTitle');
  dialog.innerHTML = `<div class="op-top">
    <button id="opBack" type="button" hidden>← ${t('返回','Back')}</button>
    <div><h2 id="opTitle" tabindex="-1"></h2><p id="opMeter"></p></div>
    <button type="button" id="opClose" aria-label="${t('关闭','Close')}">×</button>
  </div>
  <div id="opError" role="alert" hidden></div>
  <div id="opBody"></div>`;
  const $ = id => dialog.querySelector('#'+id);
  const body = $('opBody'), back = $('opBack'), error = $('opError');
  $('opMeter').textContent = meter;
  const base = '/api/v2/decisions/opsd/'+site+'/tasks';
  const controller = new AbortController();
  let desk, observer, busy = false;
  function plot(item, observation) {
    const box = $('opCurve');
    const draw = ()=>comparisonCurve(box,item.snapshot.baseline.hourly_kwh,observation.hourly_kwh);
    draw();
    observer = new ResizeObserver(draw);
    observer.observe(box);
  }
  document.body.append(dialog);
  dialog.onclose = () => {
    observer?.disconnect();
    controller.abort();
    if (current === dialog) current = null;
    dialog.remove();
  };
  $('opClose').onclick = ()=>dialog.close();
  dialog.showModal();

  async function request(path='', data) {
    const res = await fetch(base+path, {
      signal:controller.signal, cache:'no-store',
      ...(data ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)} : {})
    });
    if ([401,403].includes(res.status)) throw new Error('forbidden');
    if (!res.ok) {
      const code = (await res.json()).detail;
      throw new Error(Object.hasOwn(messages,code) ? code :
        res.status === 409 ? 'conflict' : res.status === 422 ? 'invalid' : 'unavailable');
    }
    return res.json();
  }

  async function run(action) {
    if (busy || !dialog.open) return;
    error.hidden = true;
    busy = true;
    body.setAttribute('aria-busy','true');
    body.inert = true;
    back.disabled = true;
    try { await action(); }
    catch (err) {
      if (!dialog.open) return;
      error.textContent = messages[err.message] || messages.unavailable;
      error.hidden = false;
      if (!body.children.length) body.innerHTML = `<button class="secondary" id="opRetry">${t('重新读取','Retry')}</button>`;
      if ($('opRetry')) $('opRetry').onclick = ()=>run(action);
    } finally {
      body.removeAttribute('aria-busy');
      body.inert = false;
      back.disabled = false;
      busy = false;
    }
  }

  function page(title, html, previous) {
    observer?.disconnect();
    error.hidden = true;
    $('opTitle').textContent = title;
    back.hidden = !previous;
    back.onclick = ()=>run(previous);
    body.innerHTML = html;
    body.scrollTop = 0;
    $('opTitle').focus({preventScroll:true});
  }

  async function list(offerPlan=false) {
    desk = await request();
    if (offerPlan && plan && desk.can_write) return assign();
    page(t('整改台账','Meter tasks'),taskList(desk.items,desk.can_write));
    const entries = body.querySelectorAll('[data-task]');
    entries.forEach(button=>button.onclick = ()=>run(async()=>detail(await request('/'+button.dataset.task))));
    if ($('opFilter')) $('opFilter').onchange = e=>{
      const match = e.target.value;
      entries.forEach(b=>b.hidden = Boolean(match && b.dataset.status !== match));
      $('opNoMatch').hidden = [...entries].some(b=>!b.hidden);
    };
  }

  function assign() {
    page(t('分派整改任务','Assign task'),assignForm(plan,desk.subject),list);
    const form = $('opNew');
    const {kind,due_date:due} = form.elements;
    kind.onchange = ()=>{
      const field = kind.value === 'field';
      toggle($('opField'),field);
      $('opReplayHint').hidden = field;
      due.value = field ? desk.today_utc : plan.date_utc;
    };
    kind.onchange();
    form.onsubmit = e=>{
      e.preventDefault();
      const data = new FormData(form);
      run(async()=>{
        const scenario = {date_utc:plan.date_utc,mode:plan.mode,...plan.limits};
        if (plan.price_source==='custom') scenario.prices_yuan_per_kwh = plan.prices_yuan_per_kwh;
        const payload = {scenario,plan_token:plan.plan_token};
        for (const k of ['owner','actor','kind','action','reason','due_date']) payload[k]=data.get(k);
        if (payload.kind==='field') payload.baseline = await readEvidence(data);
        detail(await request('', payload));
      });
    };
  }

  function detail(item) {
    page(t('整改详情','Task details'),taskDetail(item,desk.can_write),list);
    if (item.events.at(-1).review) plot(item,item.events.at(-1).observation);
    body.querySelectorAll('[data-operation]').forEach(b=>b.onclick = ()=>action(item,b.dataset.operation));
  }

  function action(item, op) {
    page(t('更新任务','Update task'),actionForm(item,op,desk.today_utc,desk.subject),
      async()=>detail(await request('/'+item.id)));
    const form = $('opEvent'), review = op==='review', field = item.kind==='field';
    let checked;
    if (review) toggle($('opConfirm'), false);
    function resetPreview() {
      checked = null;
      observer?.disconnect();
      $('opResult').replaceChildren();
      toggle($('opConfirm'),false);
      toggle($('opEvidence'),true);
      form.elements.note.value = '';
      if (field) form.elements.comparable.value = '';
    }
    form.onsubmit = e=>{
      e.preventDefault();
      const data = new FormData(form);
      run(async()=>{
        if (review && !checked) {
          const inputs = {revision:item.revision};
          if (field) inputs.after = await readEvidence(data);
          const result = await request('/'+item.id+'/review', inputs);
          checked = {review_token:result.review_token, ...inputs};
          toggle($('opEvidence'), false);
          $('opResult').innerHTML = comparison(result.review,item.snapshot.baseline,result.observation)+
            (field ? `<button type="button" id="opReplace" class="secondary">${t('更换读数','Change readings')}</button>` : '');
          if (field) $('opReplace').onclick = resetPreview;
          toggle($('opConfirm'),true);
          plot(item,result.observation);
          body.scrollTop = 0;
          return;
        }
        const payload = {operation:op, revision:item.revision, actor:data.get('actor'), note:data.get('note'), ...checked};
        if (field && op==='implement') {
          payload.implemented_on = data.get('implemented_on');
          payload.execution_ref = data.get('execution_ref');
        }
        if (field && review) payload.comparable = data.get('comparable') === 'yes';
        detail(await request('/'+item.id+'/events',payload));
      });
    };
  }

  page(t('正在读取台账…','Loading tasks…'),'');
  run(()=>list(true));
}

import {esc, num, period, enableCharts, breakdown, prediction, schedule, reviewed} from './evidence.js';

const $ = id => document.getElementById(id);
const api = '/api/v2/decisions';
const statusNames = {assigned:'已分派', in_progress:'执行中', implemented:'待复核', reviewed:'已复核', cancelled:'已取消'};
const verbs = {assign:'分派任务', start:'开始执行', implement:'记录实施', review:'确认复核', cancel:'取消任务'};
const state = {alerts:[], tasks:[], group:'alerts', id:null, tab:'analysis', plan:null};
let version=0, noticeTimer;
const dataSource = () => state.group === 'alerts' ? state.alerts : state.tasks;
const current = () => state.group === 'alerts' ? state.snapshot : state.task?.snapshot;
const incident = row => row.incident || row;
const matchedTask = snapshot => state.tasks.find(t => t.case_key===snapshot.case_key && t.status!=='cancelled');
const endpoint = id => '/incidents/'+encodeURIComponent(id);
const taskPath = id => '/tasks/'+encodeURIComponent(id);

function plus(day, n) {
  const d = new Date(day+'T00:00:00Z');
  d.setUTCDate(d.getUTCDate()+n);
  return d.toISOString().slice(0,10);
}
async function request(route, body) {
  const res=await fetch(api+route, body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
  const result=await res.json().catch(()=>null);
  if(!res.ok || result==null) throw new Error(result?.detail || '请求失败，请检查本机服务');
  return result;
}
function notice(message) {
  clearTimeout(noticeTimer);
  $('notice').textContent=message;
  $('notice').hidden=false;
  noticeTimer=setTimeout(()=>{$('notice').hidden=true;},4000);
}
function warning(error) {
  return `<p class="notice alert" role="alert">${esc(error.message)}</p>`;
}
function expanded(isOpen) {
  $('sidebar').classList.toggle('expanded',isOpen);
  $('toggle').setAttribute('aria-expanded',String(isOpen));
  $('toggle').textContent=isOpen?'收起列表 ↑':'展开列表 ↓';
}
function setupFilters() {
  const alerts=state.group==='alerts';
  $('alerts').setAttribute('aria-pressed',String(alerts));
  $('tasks').setAttribute('aria-pressed',String(!alerts));
  const shops=new Map(dataSource().map(row=>[incident(row).workshop_code,incident(row).workshop]));
  const codes=[...shops.keys()].filter(Boolean).sort();
  $('workshop').replaceChildren(new Option('全部车间',''),...codes.map(k=>new Option(k+' '+shops.get(k),k)));
  const types=alerts ? {month:'月度环比',day:'日单耗'} : statusNames;
  $('type').replaceChildren(new Option(alerts?'全部类别':'全部状态',''),...Object.entries(types).map(([k,v])=>new Option(v,k)));
}
function list() {
  const focused=document.activeElement?.dataset.id;
  const alerts=state.group==='alerts';
  const filter=$('type').value, code=$('workshop').value;
  const rows=dataSource().filter(row=>(!code || incident(row).workshop_code===code)
    && (!filter || (alerts?row.period:row.status)===filter));
  $('match').textContent=`${rows.length} 条${alerts?'预警':'任务'} · ${alerts?'预警日期倒序':'最近立项优先'}`;
  $('queue').innerHTML=rows.map(row=>{
    const e=incident(row), flag=alerts ? matchedTask(e) : row;
    const signal=e.period==='month'?num(e.value,2,true)+'%':num(e.z_score)+'σ';
    const subtitle=alerts?period(e)+' · '+e.metric:row.owner+' · '+row.due_date+' 到期';
    return `<button data-id="${esc(row.id)}" aria-current="${state.id===row.id}">
      <span class="spread"><b>${esc(e.workshop)}</b>${alerts?`<strong>${signal}</strong>`:''}</span>
      ${alerts?'':`<span class="word">${esc(row.action)}</span>`}
      <small class="spread">${esc(subtitle)} ${flag?`<span class="chip">${statusNames[flag.status]}</span>`:''}</small>
    </button>`;
  }).join('') || '<div class="empty">当前没有匹配记录</div>';
  if(focused) $('queue').querySelector('[aria-current="true"]')?.focus({preventScroll:true});
  return rows;
}
function switchGroup(group,id) {
  if (state.busy) return;
  state.group=group;
  setupFilters();
  const rows=dataSource();
  if(id && !rows.some(x=>x.id===id)) {
    choose(null);
    $('detail').innerHTML='<p class="notice alert">这条记录不在当前数据源中，请从列表重新选择。</p>';
    expanded(true);
    return;
  }
  choose(id || rows[0]?.id);
}
async function choose(id,keepOpen=false) {
  if (state.busy) return;
  const serial=++version;
  Object.assign(state,{id,plan:null,tab:'analysis',task:null,snapshot:null});
  history.replaceState(null,'','#'+state.group+(id?'/'+id:''));
  if(!keepOpen) expanded(false);
  list();
  $('detail').scrollTop=0;
  if(!id) {
    $('detail').innerHTML=state.group==='tasks' && !state.tasks.length ?
      '<div class="empty"><h2>还没有整改任务</h2><p>选择一条预警，核对依据后即可立项。</p><button id="back">查看预警 →</button></div>' :
      '<div class="empty">请调整筛选条件或刷新数据。</div>';
    if($('back')) $('back').onclick=()=>switchGroup('alerts');
    return;
  }
  $('detail').innerHTML='<p class="loading" role="status">正在核对车间和日期…</p>';
  try {
    const alerts=state.group==='alerts';
    const payload=await request(alerts?endpoint(id):taskPath(id));
    if(serial!==version) return;
    if(alerts) state.snapshot=payload;
    else state.task=payload;
    render();
  } catch(e) {
    if(serial===version) $('detail').innerHTML=warning(e);
  }
}
async function refresh(group=state.group, target=state.id) {
  if(state.busy) return;
  const serial=++version;
  $('refresh').disabled=true;
  $('alerts').disabled=$('tasks').disabled=true;
  const [alerts,tasks]=await Promise.allSettled([request('/incidents'),request('/tasks')]);
  $('refresh').disabled=false;
  $('alerts').disabled=$('tasks').disabled=false;
  if(serial!==version) return;
  state.alerts=alerts.value?.items || [];
  state.tasks=tasks.value?.items || [];
  state.today=alerts.value?.today || new Date().toISOString().slice(0,10);
  $('nAlerts').textContent=state.alerts.length;
  $('nTasks').textContent=state.tasks.length;
  $('source').textContent=alerts.value?.demo?'模拟快照':alerts.value?.backend==='mysql'?'MySQL 数据':alerts.value?'CSV 快照':'数据不可用';
  state.trouble=alerts.reason || tasks.reason;
  if(alerts.reason && group==='alerts') {group='tasks';target=null;}
  if(tasks.reason && group==='tasks') {group='alerts';target=null;}
  switchGroup(group,target);
  if(state.trouble && !dataSource().length) $('detail').innerHTML=warning(state.trouble);
}

function render() {
  const s=current(), e=s.incident, t=state.task, linked=matchedTask(s);
  const action=t ? `<div class="line"><button id="download">下载任务记录</button><button class="secondary" id="origin">查看预警</button></div>` : linked ?
    `<button class="primary" id="openTask">查看任务 →</button>` : s.blockers.length||state.trouble ? '' :
    '<button class="primary" id="create">＋ 新建整改任务</button>';
  $('detail').innerHTML=`<article>
    <div class="spread heading"><div>
      <div class="kicker"><b>${esc(e.workshop_code)}</b><span>${esc(period(e))}</span><span>${esc(e.metric)}</span></div>
      <div class="line"><h1>${esc(e.workshop)}</h1>${t||linked?`<span class="chip">${statusNames[(t||linked).status]}</span>`:''}</div>
    </div>${action}</div>
    ${state.trouble?warning(state.trouble):''}
    ${s.blockers.map(m=>warning(new Error(m))).join('')}
    ${t?'<div id="body"></div>':`<div class="tabs2" aria-label="分析方式">
      <button data-tab="analysis">变化分析</button><button data-tab="forecast">7 日预测</button>
      <button data-tab="plan">移峰试算</button><button data-tab="sources">证据明细</button></div><div id="body"></div>`}
    <div class="foot muted"><span>${s.demo?'模拟数据回放 · ':''}${esc(e.evidence_source.split('_')[0])} · Q07 · Q28　截点 ${esc(s.cutoff)}</span>
      <span><a href="/diagnostics">诊断工作台 ↗</a>　<a href="/decisions/docs">决策接口 ↗</a>　<a href="/applications">全部应用 ↗</a></span>
    </div></article>`;
  if(t) {
    $('origin').onclick=()=>switchGroup('alerts',linkedAlert(t));
    $('download').onclick=()=>{
      const link=document.createElement('a');
      link.href=URL.createObjectURL(new Blob([JSON.stringify(t,null,2)],{type:'application/json'}));
      link.download='energytrace-'+t.id+'-v'+t.revision+'.json';
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    };
    if(!linkedAlert(t)) $('origin').hidden=true;
    taskView(t);
  } else {
    if($('create')) $('create').onclick=()=>openForm(s);
    if($('openTask')) $('openTask').onclick=()=>switchGroup('tasks',linked.id);
    for(const button of document.querySelectorAll('[data-tab]')) button.onclick=()=>tab(button.dataset.tab);
    tab(state.tab);
  }
}
function linkedAlert(t) {
  return state.alerts.find(a=>a.case_key===t.case_key)?.id;
}
function sources(s) {
  const f=s.feedback, e=s.incident;
  const rows=(s.analysis?.trend || []).map(p=>`<tr>
    <td>${esc(p.day)}</td><td>${p.production_day===false?'停产':p.production_day?'生产':'未知'}</td>
    <td>${num(p.energy_tce,6)}</td><td>${num(p.quantity,3)}</td><td>${num(p.cost_yuan)}</td></tr>`).join('');
  return `<div class="block"><h2>原始预警与诊断反馈</h2>
    <p>${esc(e.evidence_source)}　${esc(e.workshop_code)} · ${esc(period(e))}</p>
    <p>${esc(e.metric)} ${num(e.value,4)} ${esc(e.unit)}　${e.period==='month'?'阈值':'车间均值'} ${num(e.expected,4)} ${esc(e.unit)}</p>
    <p>${f ? `${esc(f.operator)} · ${esc(f.reason)}　${esc(f.action)}`:'尚无操作员反馈。'}</p>
    <p class="muted">Q07 提供产量单位。Q28 提供能耗、费用、产量和生产日标记。打开诊断工作台可按车间、日期核查原始信号。</p>
    </div>${rows?`<div class="block"><h2>日度依据</h2><div class="table-wrap" tabindex="0"><table>
      <thead><tr><th>日期</th><th>状态</th><th>能耗 · tce</th><th>产量 · ${esc(s.analysis.after.unit)}</th><th>费用 · 元</th></tr></thead>
      <tbody>${rows}</tbody></table></div></div>`:''}`;
}
function tab(key) {
  state.tab=key;
  const s=state.snapshot;
  for(const b of document.querySelectorAll('[data-tab]')) b.setAttribute('aria-pressed',String(b.dataset.tab===key));
  if(key==='plan') planView(s);
  else $('body').innerHTML=key==='analysis'?breakdown(s):key==='forecast'?prediction(s.forecast,s.forecast_gap):sources(s);
  enableCharts($('body'));
}

function planView(s) {
  if(s.blockers.length) {
    $('body').innerHTML='<p class="empty">请先补齐证据或核对诊断结论。</p>';
    return;
  }
  const path=endpoint(s.incident.id), unit=esc(s.analysis.after.unit);
  const sample=api+path+'/hourly.csv?token='+s.token;
  const prior=state.plan?.inputs;
  $('body').innerHTML=`<div class="plan-grid">
    <form id="simulate" class="block">
      <h2>${plus(s.cutoff,1)} 移峰试算</h2>
      <p class="muted">${esc(s.incident.workshop_code)} · ${unit}。填写分时电价、原计划产量、小时产能及过去 4 周同一时刻的基础负荷。</p>
      <a href="${sample}" download>下载 24 小时${s.demo?'演示表':'空表'} ↓</a>
      ${s.demo?'<button class="secondary" type="button" id="example">载入模拟参数</button>':''}
      <label>小时数据 · UTF-8 CSV<input type="file" name="sheet" accept=".csv"></label>
      <div class="muted" id="filename">${prior?'已保留本次试算的小时数据':'尚未载入'}</div>
      <label>每${unit}用电量 · kWh<input type="number" min="0.000001" step="any" name="factor" required></label>
      <label>功率上限 · kW<input type="number" min="0.000001" step="any" name="limit" required></label>
      <label>数据依据<input name="source" maxlength="240" required placeholder="如电价单、计量批次、排产版本"></label>
      <p class="error" role="alert"></p><button class="primary" type="submit">计算移峰方案</button>
    </form>
    <div><div id="planResult" class="block">${state.plan?schedule(state.plan.outcome):''}</div>
      <div class="notice"><h3>先核对约束，再考虑移峰</h3>
      <p>按前 4 周同一小时基础负荷的中位数估算次日基础功率。基础负荷应剔除待排产工序，避免重复计量。</p>
      <p>连续分配模型保持总产量不变，同时受小时产能和功率上限约束。试算不会下发到设备。${s.demo?'演示参数与车间实测无关。':''}</p></div>
    </div></div>`;
  const form=$('simulate'), fields=form.elements, error=form.querySelector('.error');
  let csv=prior?.csv, edit=0;
  function populate(data,label) {
    csv=data.csv;
    fields.factor.value=data.kwh_per_unit;
    fields.limit.value=data.site_limit_kw;
    fields.source.value=data.source;
    $('filename').textContent=label;
  }
  if(prior) populate(prior,'已保留本次试算的小时数据');
  function clear() {
    edit++;
    state.plan=null;
    $('planResult').replaceChildren();
    error.textContent='';
  }
  form.oninput=clear;
  fields.sheet.onchange=()=>{
    csv=null;
    $('filename').textContent=fields.sheet.files[0]?.name || '尚未载入';
  };
  if($('example')) $('example').onclick=async ev=>{
    clear();
    const started=edit;
    const button=ev.currentTarget;
    button.disabled=true;
    try {
      const res=await fetch(sample);
      if(!res.ok) throw new Error('演示输入加载失败，请刷新预警');
      const data=await res.text();
      if(!form.isConnected || edit!==started) return;
      fields.sheet.value='';
      populate({csv:data,kwh_per_unit:20,site_limit_kw:400,source:'演示参数，仅用于验证求解器'},'已载入 24 小时模拟数据');
    } catch(e) {error.textContent=e.message;}
    finally {button.disabled=false;}
  };
  form.onsubmit=async ev=>{
    ev.preventDefault();
    const button=form.querySelector('[type=submit]');
    button.disabled=true;
    clear();
    const started=edit;
    try {
      const file=fields.sheet.files[0];
      if(file && file.size>32768) throw new Error('小时数据仅接受 32 KB 以内的 CSV');
      if(file) {
        const text=await file.text();
        if(edit!==started) return;
        csv=text;
      }
      if(!csv) throw new Error('请先载入小时数据');
      const inputs={csv,source:fields.source.value,kwh_per_unit:fields.factor.valueAsNumber,site_limit_kw:fields.limit.valueAsNumber};
      const response=await request(path+'/simulation',{token:s.token,plan:inputs});
      if(!form.isConnected || edit!==started) return;
      state.plan={inputs,...response};
      $('planResult').innerHTML=schedule(response.outcome);
      enableCharts($('planResult'));
      $('planResult').scrollIntoView({block:'nearest'});
    } catch(e) {error.textContent=e.message;}
    finally {button.disabled=false;}
  };
}

function openForm(s) {
  const form=$('newTask');
  form.reset();
  form.querySelector('.error').textContent='';
  $('assignContext').textContent=s.incident.workshop+' · '+period(s.incident)+' · '+s.incident.metric;
  form.elements.due_date.min=plus(s.cutoff,1);
  form.elements.due_date.value=plus(s.demo?s.cutoff:state.today,7);
  $('attachBox').hidden=!state.plan;
  $('lock').textContent=`锁定 ${s.baseline[0].day} 至 ${s.cutoff} 的 28 天数据。实施日次日起观察 28 天，复核单耗变化。`;
  $('assign').showModal();
}

async function submit(form,path,body) {
  const button=form.querySelector('[type=submit]'), error=form.querySelector('.error');
  if(state.busy) return;
  state.busy=true;
  button.disabled=true;
  error.textContent='';
  const original=button.textContent;
  button.textContent='正在核对…';
  try {
    const saved=await request(path,body);
    $('assign').close();
    state.busy=false;
    notice('已保存 · '+statusNames[saved.status]);
    await refresh('tasks',saved.id);
  } catch(e) {error.textContent=e.message;}
  finally {state.busy=false;button.disabled=false;button.textContent=original;}
}
$('newTask').onsubmit=ev=>{
  ev.preventDefault();
  const form=ev.target, body=Object.fromEntries(new FormData(form));
  if(body.attach && state.plan) {body.plan=state.plan.inputs;body.plan_token=state.plan.token;}
  delete body.attach;
  body.token=state.snapshot.token;
  submit(form,endpoint(state.id)+'/tasks',body);
};
$('assign').oncancel=e=>{if(state.busy)e.preventDefault();};
$('close').onclick=()=>{if(!state.busy)$('assign').close();};

function taskView(t) {
  const s=t.snapshot, before=s.baseline, last=t.events.at(-1);
  const next={assigned:'start',in_progress:'implement',implemented:'review'}[t.status];
  const actions=next?`<form id="transition" class="block">
    <h2>下一步</h2>
    <label>操作<select name="operation"><option value="${next}">${verbs[next]}</option><option value="cancel">取消任务并留档</option></select></label>
    <label>经办人<input name="actor" maxlength="64" required></label>
    ${next==='implement'?`<label id="when">实际实施日<input type="date" name="implemented_on" min="${plus(s.cutoff,1)}" max="${state.today}" required></label>`:''}
    <label>处理记录<textarea name="note" required maxlength="1200" placeholder="请填写依据、现场记录或工单编号"></textarea></label>
    <p class="error" role="alert"></p><button class="primary" type="submit">${verbs[next]}</button>
    </form>`:'';
  $('body').innerHTML=`<div class="task">
    <section class="block"><div class="spread"><h2>整改记录</h2><span class="muted">版本 ${t.revision}</span></div>
      <p class="muted">负责人 ${esc(t.owner)}　计划完成 ${esc(t.due_date)}</p>
      <h3>整改措施</h3><p class="taskdata">${esc(t.action)}</p>
      <h3>锁定基期</h3><p>${esc(before[0].day)} 至 ${esc(s.cutoff)} · 28 天</p>
      <details><summary>立项时的预警与建议</summary><p>${esc(s.incident.metric)} ${num(s.incident.value,4)} ${esc(s.incident.unit)}</p>
        <p>${esc(s.analysis.advice)}</p><p class="muted">证据版本 ${esc(s.token.slice(0,16))}</p></details>
      ${t.plan?`<details><summary>已附移峰试算</summary>${schedule(t.plan.outcome)}</details>`:''}
      <div class="eventlist">${[...t.events].reverse().map(e=>`<div class="event">
        <b>${verbs[e.operation]} · ${esc(e.actor)}</b>
        <p class="muted">${esc(new Date(e.recorded_at).toLocaleString('zh-CN',{hour12:false}))}${e.implemented_on?'　实施日 '+esc(e.implemented_on):''}</p>
        <p>${esc(e.note)}</p></div>`).join('')}</div>
    </section>
    <div>${actions}<div class="notice">${next==='review' || last.review ?
     '复核仅比较两期单耗，不把移峰试算金额或人工判断计入实际节能量。':'每次操作保留经办人和记录。立项不改变原始告警，也不会自动控制设备。'}</div></div>
    </div><div id="preview"></div>`;
  if(last.review) $('preview').innerHTML=`<section class="block"><h2>已确认的复核结果</h2>${reviewed(last.review)}</section>`;
  if(!next) return;
  const form=$('transition'), fields=form.elements, button=form.querySelector('[type=submit]');
  let reviewToken=null;
  function update() {
    const op=fields.operation.value;
    if($('when')) {
      $('when').hidden=op!=='implement';
      fields.implemented_on.disabled=op!=='implement';
    }
    button.disabled=op==='review' && !reviewToken;
    button.textContent=verbs[op];
    fields.note.placeholder={cancel:'取消原因和复查依据',implement:'实际采取的措施及现场凭据',start:'核查安排和实施计划',review:'记录复核结论和其他可能影响因素'}[op];
  }
  fields.operation.onchange=update;
  update();
  if(next==='review') {
    const view=$('preview');
    view.innerHTML='<p class="loading">正在按锁定基期复核…</p>';
    request(taskPath(t.id)+'/review').then(data=>{
      if(!view.isConnected) return;
      reviewToken=data.token;
      view.innerHTML=`<section class="block"><h2>复核预览</h2>${reviewed(data.review)}</section>`;
      form.before(view);
      update();
    }).catch(e=>{
      if(!view.isConnected) return;
      view.innerHTML=warning(new Error(`观察期 ${plus(last.implemented_on,1)} 至 ${plus(last.implemented_on,28)}。${e.message}`));
      form.before(view);
    });
  }
  form.onsubmit=ev=>{
    ev.preventDefault();
    const body=Object.fromEntries(new FormData(form));
    body.revision=t.revision;
    if(body.operation==='review') body.review_token=reviewToken;
    submit(form,taskPath(t.id)+'/events',body);
  };
}

function theme(value) {
  document.documentElement.dataset.theme=value;
  $('theme').setAttribute('aria-pressed',String(value==='dark'));
}
theme(localStorage.getItem('energy-theme') || (matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light'));
$('theme').onclick=()=>{
  const next=document.documentElement.dataset.theme==='dark'?'light':'dark';
  localStorage.setItem('energy-theme',next);
  theme(next);
};
$('toggle').onclick=()=>expanded(!$('sidebar').classList.contains('expanded'));
$('alerts').onclick=()=>switchGroup('alerts');
$('tasks').onclick=()=>switchGroup('tasks');
$('refresh').onclick=()=>refresh();
$('queue').onclick=e=>{
  const target=e.target.closest('[data-id]');
  if(target) choose(target.dataset.id);
};
$('type').onchange=$('workshop').onchange=()=>{
  const rows=list();
  expanded(true);
  choose(rows[0]?.id,true);
};
const saved=location.hash.match(/^#(tasks|alerts)(?:\/([a-f0-9]{24,32}))?$/);
refresh(saved?.[1] || 'alerts',saved?.[2] || null);

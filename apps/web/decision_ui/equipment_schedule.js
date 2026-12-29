import {num} from './evidence.js';

const endpoint = '/api/v2/decisions/equipment-schedule';
const fields = [
  ['min_rate', '最低开机产量', 0, 1e9, 'any'],
  ['min_down', '最短停机（小时）', 0, 23],
  ['min_up', '最短开机（小时）', 1, 23],
  ['max_starts', '最多启动次数', 1, 1000],
  ['maintenance_hours', '检修小时（0–23，逗号分隔）']
];

function node(tag, cls='', ...children) {
  const el = document.createElement(tag);
  el.className = cls;
  el.append(...children);
  return el;
}

function control(parent, target, [key, label, min, max, step=1], device='') {
  const hours = key === 'maintenance_hours';
  const input = node('input');
  input.name = device ? device + '.' + key : key;
  if (hours) {
    input.placeholder = '例如 0,1,5';
    input.value = (target[key] ?? []).join(',');
  } else {
    Object.assign(input, {type:'number', min, max, step, required:true, value:target[key] ?? 0});
  }
  parent.append(node('label', hours ? 'eq-hours' : '', label, input));
  return () => {
    const raw = input.value.trim();
    const parts = raw ? raw.split(/\s*[,，]\s*/) : [];
    const invalid = hours ? parts.some(h => !/^\d+$/.test(h) || Number(h)>23) : !input.validity.valid;
    if (invalid) {
      input.focus();
      const hint = hours ? '请用逗号分隔 0–23 的整数' :
        (step===1 ? '请输入 ' + min + '–' + max + ' 的整数' : min>0 ? '请输入大于零的有效功率' : '请输入有效的非负数');
      throw new Error(device + ' ' + label + ' · ' + hint);
    }
    target[key] = hours ? [...new Set(parts.map(Number))].sort((a,b)=>a-b) : input.valueAsNumber;
  };
}

function buildInputs(box, inputs) {
  const site = node('div', 'eq-site');
  const readers = [control(site, inputs, ['site_limit_kw','全厂功率上限（kW）', Number.MIN_VALUE, 1e9, 'any'])];
  const grid = node('div','eq-grid');
  for (const spec of inputs.equipment) {
    const hours = spec.baseline_on.flatMap((on,h)=>on ? [h] : []);
    const info = '产能 ' + spec.rate + ' · 爬坡上限 ' + spec.ramp + ' · 日需求 ' + spec.demand;
    const card = node('fieldset','eq-card',node('legend','',spec.id),
      node('div','muted eq-hours',info,node('br'),'基线开机小时 ' + (hours.join(', ') || '无')));
    for (const field of fields) readers.push(control(card, spec, field, spec.id));
    grid.append(card);
  }
  box.replaceChildren(site, grid);
  return () => readers.forEach(read=>read());
}

function results(inputs, data) {
  const summary = node('div','eq-summary');
  for (const [label,value] of [
    ['原方案成本（元）',num(data.baseline_cost_yuan)],
    ['优化后成本（元）',num(data.optimized_cost_yuan)],
    ['预计日省费（元）',num(data.daily_saving_yuan)],
    ['峰值功率 · 基线 → 优化（kW）',num(data.baseline_peak_kw)+' → '+num(data.optimized_peak_kw)]
  ]) summary.append(node('div','',label,node('strong','',value)));

  const header = node('tr','',node('th','','时刻'),node('th','','元/kWh'));
  const pairs = inputs.equipment.map(spec => {
    header.append(node('th','',spec.id+' 原方案'),node('th','',spec.id+' 优化'));
    return [spec, data.schedules.find(s=>s.id===spec.id)];
  });
  const body = node('tbody');
  inputs.prices.forEach((price,h) => {
    const row = node('tr','',node('td','',String(h).padStart(2,'0')+':00'),node('td','',num(price,3)));
    for (const [spec,schedule] of pairs) {
      const cell = (on,units) => spec.maintenance_hours.includes(h) ? node('td','eq-maint','检修') :
        on ? node('td','eq-on','开机 '+num(units)) : node('td','muted','停机');
      row.append(cell(spec.baseline_on[h],spec.baseline_units[h]),cell(schedule.on[h],schedule.units[h]));
    }
    body.append(row);
  });
  const table = node('div','table-wrap',node('table','',node('thead','',header),body));
  table.tabIndex = 0;
  return node('section','block',summary,node('h2','','24 小时排程 · 启停与产量'),table,
    node('h2','','模型假设'),node('p','muted',data.assumptions));
}

export function mountEquipmentSchedule(container) {
  const box = node('div');
  const reset = node('button','secondary','重置示例');
  reset.type = 'button';
  const run = node('button','primary','试算设备排程');
  const error = node('p','error');
  error.setAttribute('role','alert');
  const status = node('span','muted');
  status.setAttribute('role','status');
  const output = node('div');
  const form = node('form','block eq-form',
    node('div','spread',node('h2','','单日设备排程'),reset),
    node('p','notice','仅试算不控制现场设备 · 使用独立示例和模拟电价，检修须避开基线开机时段。'),
    box,error,node('div','line',run,status));
  form.noValidate = true;
  container.replaceChildren(form,output);

  let controller, inputs, read;
  function invalidate() {
    controller?.abort();
    output.replaceChildren();
    error.textContent = status.textContent = '';
    run.disabled = !read;
  }
  async function request(demo) {
    if (demo) {
      read = null;
      box.replaceChildren();
    }
    invalidate();
    controller = new AbortController();
    const {signal} = controller;
    run.disabled = true;
    status.textContent = demo ? '正在载入示例…' : '正在试算…';
    try {
      if (!demo) read();
      const response = await fetch(endpoint+(demo ? '/demo' : '/simulate'), demo ? {signal} :
        {signal,method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(inputs)});
      const data = await response.json().catch(()=>null);
      if (signal.aborted) return;
      if (!response.ok || data == null) throw new Error(data?.detail || '请求失败 '+response.status);
      if (demo) {
        inputs = data.inputs;
        read = buildInputs(box, inputs);
        status.textContent = '示例已载入';
      } else {
        output.append(results(inputs,data));
        status.textContent = data.constraints_reconciled ? '试算完成 · 约束已核验' : '试算完成';
      }
    } catch (e) {
      if (signal.aborted) return;
      status.textContent = '';
      error.textContent = (demo ? '示例载入失败，请重置重试。' : '试算失败 · ') + e.message;
    } finally {
      if (!signal.aborted) run.disabled = !read;
    }
  }
  reset.addEventListener('click',()=>request(true));
  form.addEventListener('input',invalidate);
  form.addEventListener('submit',event=>{
    event.preventDefault();
    if (!run.disabled) request(false);
  });
  request(true);
  return () => controller?.abort();
}

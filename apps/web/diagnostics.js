'use strict';
const $ = id => document.getElementById(id);
const states = {pending:'待核查', confirmed:'已确认异常', false_positive:'误报', resolved:'已处理'};
const OPERATOR_KEY = 'energy_diag_operator';
let offset = 0, total = 0, selected = null, requestVersion = 0, detailVersion = 0;
let submittedFilters = new URLSearchParams();
let currentPlantId = new URLSearchParams(location.search).get('plant_id') || 'P01';
let currentForecast = new URLSearchParams(location.search).get('forecast') === 'auto' ? 'auto' : 'baseline';

(function markEmbed() {
  try {
    const qp = new URLSearchParams(location.search);
    if (qp.get('embed') === '1' || window.self !== window.top) {
      document.documentElement.classList.add('embed');
      document.body.classList.add('embed');
    }
    if (qp.get('host') === 'opsd') {
      document.documentElement.classList.add('host-opsd');
    }
  } catch (_) {
    document.documentElement.classList.add('embed');
    document.body.classList.add('embed');
  }
})();

function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function message(text = '', isOk = false) {
  const el = $('message');
  el.textContent = text;
  el.classList.toggle('is-ok', Boolean(text && isOk));
}
function localTime(value) {
  return value ? new Date(value).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai'}) : '未知';
}
function savedOperator() {
  try { return localStorage.getItem(OPERATOR_KEY) || ''; } catch { return ''; }
}
function rememberOperator(name) {
  try { if (name) localStorage.setItem(OPERATOR_KEY, name); } catch {}
}
function shortUnit(unit) {
  if (!unit) return '';
  if (unit === '%') return '%';
  if (unit.startsWith('kgce')) return 'kgce';
  return unit;
}

async function api(path, body) {
  const response = await fetch(path, body !== undefined ? {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
  } : {});
  let data;
  try { data = await response.json(); }
  catch { throw Error('服务返回异常，请稍后重试'); }
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : '输入无效，请检查填写内容');
  return data;
}

function sourceLabel(path) {
  const name = path.split(/[\\/]/).pop();
  // Legacy filenames are retained in the evidence API for reproducibility.
  if (name.startsWith('03_英国')) return '爱尔兰制造厂 · 车间日用电（03）';
  if (name.startsWith('04_英国')) return '爱尔兰制造厂 · 年度表计排名（04）';
  return name;
}

function plantLinks() {
  const params = new URLSearchParams();
  if (currentPlantId === 'P01') params.set('mode', 'sim');
  else params.set('plant', currentPlantId);
  if (currentPlantId === 'OPSD_DE') params.set('forecast', currentForecast);
  $('plant-home').href = '/opsd/?' + params;
  $('plant-report').href = currentPlantId === 'P01' ? '/report' :
    '/real-report/' + encodeURIComponent(currentPlantId) +
    (currentPlantId === 'OPSD_DE' ? '?forecast=' + currentForecast : '');
}

function table(rows) {
  const wrap = node('div', undefined, 'scroll');
  if (!rows.length) { wrap.textContent = '当前批次没有相关明细'; return wrap; }
  const keys = [...new Set(rows.flatMap(row => Object.keys(row)))];
  const t = node('table'), thead = node('thead'), tbody = node('tbody'), head = node('tr');
  keys.forEach(key => head.append(node('th', key)));
  thead.append(head);
  rows.forEach(row => {
    const tr = node('tr');
    keys.forEach(key => {
      const value = row[key] ?? '—';
      tr.append(node('td', key === '数据来源' ? sourceLabel(String(value)) : value === '' ? '—' : value));
    });
    tbody.append(tr);
  });
  t.append(thead, tbody);
  wrap.append(t);
  return wrap;
}

function clearDetail(placeholder = '选择左侧一条异常，查看证据、向 AI 提问或一键生成排查草稿。') {
  selected = null; ++detailVersion;
  $('detail').replaceChildren(node('p', placeholder, 'muted'));
}

function captureFilters() {
  submittedFilters = new URLSearchParams();
  [['workshop_code','workshop'], ['date_from','from'], ['date_to','to'],
   ['status','status'], ['sort','sort']].forEach(([key,id]) => {
    if ($(id).value) submittedFilters.set(key, $(id).value);
  });
  if ($('priority').checked) submittedFilters.set('priority_only', 'true');
  if (currentPlantId) submittedFilters.set('plant_id', currentPlantId);
  if (currentPlantId === 'OPSD_DE') submittedFilters.set('forecast', currentForecast);
}

function statusBadgeClass(status) {
  if (status === 'resolved') return 'badge badge-good';
  if (status === 'confirmed') return 'badge badge-crit';
  if (status === 'false_positive') return 'badge badge-muted';
  return 'badge badge-warn';
}

function switchPlant(plantId, notifyParent = true, forecastOverride = null) {
  const nextForecast = forecastOverride && ['baseline', 'auto'].includes(forecastOverride) ? forecastOverride : currentForecast;
  if (!plantId || (plantId === currentPlantId && nextForecast === currentForecast)) return;
  currentPlantId = plantId;
  currentForecast = nextForecast;
  offset = 0;
  selected = null;
  $('filters').reset();
  if ($('forecast')) $('forecast').value = currentForecast;
  // Do not leave the previous plant's numbers or clickable rows under the new heading.
  total = 0;
  $('workshop').replaceChildren(new Option('全部车间 / 厂房', ''));
  $('summary').replaceChildren();
  $('list').replaceChildren();
  $('quality-banner').hidden = true;
  $('count').textContent = '…';
  $('page').textContent = '';
  $('updated').textContent = '正在加载…';
  $('plant-meta').replaceChildren();
  $('prev').disabled = $('next').disabled = true;
  $('forecast-wrap').hidden = currentPlantId !== 'OPSD_DE';
  document.querySelectorAll('.plant-pill').forEach(button => {
    button.classList.toggle('active', button.dataset.plantId === currentPlantId);
  });
  message();
  clearDetail('正在切换工厂并载入异常证据…');
  captureFilters();
  const u = new URL(location.href);
  u.searchParams.set('plant_id', currentPlantId);
  if (currentPlantId === 'OPSD_DE') u.searchParams.set('forecast', currentForecast);
  else u.searchParams.delete('forecast');
  try { history.replaceState(null, '', u); } catch {}
  load();
  if (notifyParent && window.parent && window.parent !== window) {
    try { window.parent.postMessage({type:'diagnostics-plant-changed', plantId: currentPlantId, forecast: currentForecast}, location.origin); } catch {}
  }
}

window.addEventListener('message', event => {
  if (event.origin !== location.origin || event.source !== window.parent || !event.data) return;
  if (event.data.type === 'set-plant' && event.data.plantId) {
    switchPlant(event.data.plantId, false, event.data.forecast || null);
  } else if (event.data.type === 'set-forecast' && event.data.forecast) {
    switchPlant(currentPlantId, false, event.data.forecast);
  }
});

function renderPlantBar(plants, activePlant) {
  const pillsEl = $('plant-pills');
  const metaEl = $('plant-meta');
  if (!pillsEl || !metaEl || !Array.isArray(plants)) return;

  pillsEl.replaceChildren();
  const realPlants = plants.filter(p => p.is_real);
  const simPlants = plants.filter(p => !p.is_real);

  const mkPill = p => {
    const b = node('button', undefined, 'plant-pill' + (p.plant_id === currentPlantId ? ' active' : ''));
    b.type = 'button';
    b.dataset.plantId = p.plant_id;
    b.title = p.name + ' · ' + p.source;
    b.append(document.createTextNode(p.short_name), node('span', String(p.incident_count ?? '—'), 'pill-cnt'));
    b.onclick = () => switchPlant(p.plant_id, true);
    return b;
  };

  if (realPlants.length) {
    pillsEl.append(node('span', '公开数据', 'plant-group-label'));
    realPlants.forEach(p => pillsEl.append(mkPill(p)));
  }
  if (simPlants.length) {
    pillsEl.append(node('span', '', 'plant-sep'));
    pillsEl.append(node('span', '模拟对照', 'plant-group-label'));
    simPlants.forEach(p => pillsEl.append(mkPill(p)));
  }

  metaEl.replaceChildren();
  if (activePlant) {
    const tag = node('span', activePlant.badge, 'plant-type-tag' + (activePlant.is_real ? '' : ' is-sim'));
    metaEl.append(tag, node('span', `${activePlant.period_range} · ${activePlant.source}`));
  }
}

async function load() {
  plantLinks();
  const version = ++requestVersion;
  const params = new URLSearchParams(submittedFilters);
  if (currentPlantId) params.set('plant_id', currentPlantId);
  if (currentPlantId === 'OPSD_DE') params.set('forecast', currentForecast);
  params.set('limit', 50); params.set('offset', offset);
  $('refresh').disabled = true;
  try {
    const data = await api('/api/v1/diagnostics?' + params);
    if (version !== requestVersion) return;
    currentPlantId = data.plant_id || currentPlantId;
    if ($('forecast-wrap')) {
      $('forecast-wrap').hidden = currentPlantId !== 'OPSD_DE';
      if ($('forecast')) $('forecast').value = currentForecast;
    }
    const qBanner = $('quality-banner');
    const qIssues = data.plant && Array.isArray(data.plant.quality_issues) ? data.plant.quality_issues : [];
    if (qBanner) {
      if (qIssues.length) {
        const preview = qIssues.slice(0, 3).map(q => {
          const obs = (q.observed !== undefined && q.expected !== undefined) ? `（${q.observed}/${q.expected} ${q.field}）` : '';
          return `${q.date} ${q.workshop_code}${obs}`;
        }).join('、');
        const extra = qIssues.length > 3 ? ` 等共 ${qIssues.length} 条` : `（共 ${qIssues.length} 条）`;
        qBanner.textContent = `数据质量提示：已单独剔除 ${preview}${extra} 采样不完整记录，未补零、不纳入统计与异常基线。`;
        qBanner.hidden = false;
      } else {
        qBanner.hidden = true;
      }
    }
    renderPlantBar(data.plants, data.plant);
    total = data.total;
    if (offset >= total && offset > 0) {
      offset = Math.max(0, Math.floor((total - 1) / 50) * 50); return await load();
    }
    $('count').textContent = total + ' 条';
    const plantTag = data.plant ? (data.plant.is_real ? `公开数据 · ${data.plant.short_name}` : data.plant.short_name) : '';
    $('updated').textContent = (plantTag ? plantTag + ' · ' : '') + '数据时间：' + localTime(data.generated_at) +
      ' · ' + (data.llm_configured ? '在线模型就绪' : '离线规则模式');
    const ms = $('model-status');
    ms.textContent = data.model_status.message;
    ms.classList.toggle('is-offline', data.model_status.state === 'offline');
    ms.classList.toggle('is-warn', ['missing_credentials','incomplete_configuration','invalid_configuration'].includes(data.model_status.state));

    const choice = $('workshop').value;
    $('workshop').replaceChildren(node('option', '全部车间 / 厂房'));
    $('workshop').firstChild.value = '';
    data.workshops.forEach(w => {
      const option = node('option', w.code + ' ' + w.name); option.value = w.code;
      $('workshop').append(option);
    });
    if ([...$('workshop').options].some(o => o.value === choice)) {
      $('workshop').value = choice;
    } else {
      $('workshop').value = '';
    }

    // Summary KPI strip
    const activeStatus = submittedFilters.get('status') || '';
    const activePriority = submittedFilters.get('priority_only') === 'true';
    $('summary').replaceChildren();
    Object.entries(states).forEach(([key,label]) => {
      const b = node('button', undefined, 'stat' + (activeStatus === key ? ' is-active' : ''));
      b.type = 'button';
      const cap = node('span');
      cap.append(node('i', '', 'dot dot-' + key), document.createTextNode(label));
      b.append(cap, node('strong', String(data.summary[key])));
      b.onclick = () => {
        $('status').value = activeStatus === key ? '' : key;
        $('filters').requestSubmit();
      };
      $('summary').append(b);
    });
    const priorityBtn = node('button', undefined, 'stat priority-stat' + (activePriority ? ' is-active' : ''));
    priorityBtn.type = 'button';
    const pcap = node('span');
    pcap.append(node('i', '', 'dot dot-priority'), document.createTextNode('优先核查 · 未处理'));
    priorityBtn.append(pcap, node('strong', String(data.summary.priority_open)));
    priorityBtn.onclick = () => {
      $('priority').checked = !activePriority;
      $('filters').requestSubmit();
    };
    $('summary').append(priorityBtn);

    // Incident Rail
    $('list').replaceChildren();
    data.items.forEach(item => {
      const cls = [
        'incident',
        item.severity === '需优先核查' ? 'sev-high' : '',
        'st-' + item.status,
        selected === item.id ? 'active' : '',
      ].filter(Boolean).join(' ');
      const b = node('button', undefined, cls);
      b.type = 'button';
      b.dataset.id = item.id;

      const top = node('div', undefined, 'inc-top');
      top.append(
        node('span', item.workshop + ' · ' + item.metric, 'inc-title'),
        node('span', item.value + ' ' + shortUnit(item.unit), 'inc-val'),
      );
      const meta = node('div', undefined, 'inc-meta');
      meta.append(
        node('span', item.event_date + ' · ' + (item.period === 'day' ? '日度' : '月度'), 'mono'),
        node('span', item.direction, 'muted'),
      );
      const tags = node('div', undefined, 'inc-tags');
      tags.append(node('span', states[item.status], statusBadgeClass(item.status)));
      if (item.severity === '需优先核查') {
        tags.append(node('span', '优先核查', 'badge badge-crit'));
      }
      b.append(top, meta, tags);
      b.onclick = async () => {
        await show(item.id);
        if (selected === item.id && matchMedia('(max-width:880px), (max-height:560px)').matches) {
          $('detail').scrollIntoView({block:'start'});
        }
      };
      $('list').append(b);
    });

    if (!data.items.length) {
      $('list').append(node('p', '当前筛选条件下没有异常。', 'muted'));
      clearDetail('当前筛选条件下暂无异常记录，可点「重置」查看全部。');
    } else if (!selected || !data.items.some(item => item.id === selected)) {
      show(data.items[0].id);
    }

    $('prev').disabled = offset === 0;
    $('next').disabled = offset + 50 >= total;
    $('page').textContent = total ? `${offset+1}–${Math.min(offset+50,total)} / ${total}` : '0';
  } catch (error) {
    if (version === requestVersion) {
      message(error.message);
      $('count').textContent = '—';
      $('updated').textContent = '加载失败，请重试';
      $('page').textContent = '';
      $('quality-banner').hidden = true;
      $('list').replaceChildren(node('p', '异常列表暂时不可用，请刷新重试。'));
      $('summary').replaceChildren(); clearDetail();
      $('prev').disabled = $('next').disabled = true;
    }
  } finally { if (version === requestVersion) $('refresh').disabled = false; }
}

function trendChart(rows, incident, trendMeta) {
  const field = trendMeta?.field || '综合能耗_tce';
  const unit = trendMeta?.unit || 'tce';
  const titleText = trendMeta?.title || (incident.period === 'day' ? '异常日前 14 天综合能耗趋势' : '异常月份日度综合能耗趋势');
  const sourceText = trendMeta?.source || '来源 Q28';

  const wrap = node('div', undefined, 'trend');
  const head = node('div', undefined, 'trend-head');
  head.append(
    node('h3', titleText),
    node('small', `${sourceText} · 单位 ${unit}`, 'mono'),
  );
  wrap.append(head);

  const valid = rows.map(row => ({date:row['日期'], value:Number(row[field])}))
    .filter(row => Number.isFinite(row.value));
  if (!valid.length) { wrap.append(node('p', '暂无趋势数据', 'muted')); return wrap; }

  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 640 184');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `${titleText}，单位 ${unit}`);

  const max = Math.max(...valid.map(r => r.value));
  const min = Math.min(...valid.map(r => r.value));
  const range = max - min || Math.max(Math.abs(max) * .1, 1);
  const padL = 62, padR = 18, padT = 18, padB = 34;
  const chartW = 640 - padL - padR, chartH = 184 - padT - padB;
  const x = i => valid.length === 1 ? padL + chartW / 2 : padL + i * chartW / (valid.length - 1);
  const y = v => padT + chartH - (v - min) * chartH / range;

  [0, 0.5, 1].forEach(frac => {
    const val = min + range * frac;
    const yy = y(val);
    const gl = document.createElementNS(ns, 'line');
    gl.setAttribute('x1', String(padL)); gl.setAttribute('x2', String(640 - padR));
    gl.setAttribute('y1', yy.toFixed(1)); gl.setAttribute('y2', yy.toFixed(1));
    gl.setAttribute('stroke', 'var(--ring)'); gl.setAttribute('stroke-dasharray', '3 3');
    svg.append(gl);
    const lbl = document.createElementNS(ns, 'text');
    lbl.setAttribute('x', String(padL - 8)); lbl.setAttribute('y', (yy + 4).toFixed(1));
    lbl.setAttribute('text-anchor', 'end'); lbl.setAttribute('font-size', '11');
    lbl.setAttribute('fill', 'var(--muted)'); lbl.setAttribute('font-family', 'var(--font-mono)');
    lbl.textContent = val >= 1000 ? Math.round(val).toLocaleString('zh-CN') : val.toFixed(1);
    svg.append(lbl);
  });

  const pts = valid.map((r, i) => `${x(i).toFixed(1)},${y(r.value).toFixed(1)}`);
  if (valid.length > 1) {
    const area = document.createElementNS(ns, 'polygon');
    const baseY = (padT + chartH).toFixed(1);
    area.setAttribute('points', `${x(0).toFixed(1)},${baseY} ${pts.join(' ')} ${x(valid.length - 1).toFixed(1)},${baseY}`);
    area.setAttribute('fill', 'var(--accent-wash)');
    svg.append(area);
  }

  const line = document.createElementNS(ns, 'polyline');
  line.setAttribute('points', pts.join(' '));
  line.setAttribute('fill', 'none');
  line.setAttribute('stroke', 'var(--accent)');
  line.setAttribute('stroke-width', '2.5');
  line.setAttribute('stroke-linejoin', 'round');
  svg.append(line);

  valid.forEach((row, i) => {
    const isHit = row.date === incident.event_date;
    const cx = x(i).toFixed(1), cy = y(row.value).toFixed(1);
    if (isHit) {
      const halo = document.createElementNS(ns, 'circle');
      halo.setAttribute('cx', cx); halo.setAttribute('cy', cy); halo.setAttribute('r', '9');
      halo.setAttribute('fill', 'var(--warn-wash)');
      svg.append(halo);
    }
    const dot = document.createElementNS(ns, 'circle');
    dot.setAttribute('cx', cx); dot.setAttribute('cy', cy); dot.setAttribute('r', isHit ? '4.5' : '3.2');
    dot.setAttribute('fill', isHit ? 'var(--warn)' : 'var(--accent)');
    const title = document.createElementNS(ns, 'title');
    title.textContent = `${row.date}：${row.value.toFixed(3)} ${unit}`;
    dot.append(title);
    svg.append(dot);
  });

  const xTicks = valid.length <= 2 ? [0, valid.length - 1] : [0, Math.floor((valid.length - 1) / 2), valid.length - 1];
  [...new Set(xTicks)].forEach(idx => {
    const lbl = document.createElementNS(ns, 'text');
    lbl.setAttribute('x', x(idx).toFixed(1));
    lbl.setAttribute('y', '174');
    lbl.setAttribute('text-anchor', idx === 0 ? 'start' : idx === valid.length - 1 ? 'end' : 'middle');
    lbl.setAttribute('font-size', '11');
    lbl.setAttribute('fill', 'var(--muted)');
    lbl.setAttribute('font-family', 'var(--font-mono)');
    lbl.textContent = valid[idx].date;
    svg.append(lbl);
  });

  wrap.append(svg, node('small', `共 ${valid.length} 个日度样本点（悬停圆点可看单日精确值；橙色高亮为异常日）`));
  return wrap;
}

function hourlyChart(hourly) {
  const wrap = node('div', undefined, 'trend');
  const head = node('div', undefined, 'trend-head');
  const peakText = hourly.peak_hour !== null && hourly.peak_hour !== undefined
    ? `峰值 ${String(hourly.peak_hour).padStart(2, '0')}:00 (${hourly.peak_kwh} kWh)` : '';
  head.append(
    node('h3', '异常日 24 小时实测负荷分布（UTC）'),
    node('small', peakText || '单位 kWh', 'mono'),
  );
  wrap.append(head);

  const hrs = hourly.hours || [];
  const prev = hourly.last_week_hours || [];
  const allVals = hrs.concat(prev).filter(v => typeof v === 'number' && Number.isFinite(v));
  const max = Math.max(...allVals, 1);

  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 640 184');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', '异常日 24 小时实测负荷分布，单位 kWh');

  const padL = 48, padR = 14, padT = 16, padB = 32;
  const chartW = 640 - padL - padR, chartH = 184 - padT - padB;
  const step = chartW / 24;
  const y = v => padT + chartH - (v / max) * chartH;

  [0, 0.5, 1].forEach(frac => {
    const val = max * frac;
    const yy = y(val);
    const gl = document.createElementNS(ns, 'line');
    gl.setAttribute('x1', String(padL)); gl.setAttribute('x2', String(640 - padR));
    gl.setAttribute('y1', yy.toFixed(1)); gl.setAttribute('y2', yy.toFixed(1));
    gl.setAttribute('stroke', 'var(--ring)'); gl.setAttribute('stroke-dasharray', '3 3');
    svg.append(gl);
    const lbl = document.createElementNS(ns, 'text');
    lbl.setAttribute('x', String(padL - 6)); lbl.setAttribute('y', (yy + 4).toFixed(1));
    lbl.setAttribute('text-anchor', 'end'); lbl.setAttribute('font-size', '10.5');
    lbl.setAttribute('fill', 'var(--muted)'); lbl.setAttribute('font-family', 'var(--font-mono)');
    lbl.textContent = val >= 100 ? Math.round(val) : val.toFixed(1);
    svg.append(lbl);
  });

  hrs.forEach((v, i) => {
    if (typeof v !== 'number') return;
    const bh = Math.max(1, (v / max) * chartH);
    const rect = document.createElementNS(ns, 'rect');
    rect.setAttribute('x', (padL + i * step + 2).toFixed(1));
    rect.setAttribute('y', (padT + chartH - bh).toFixed(1));
    rect.setAttribute('width', Math.max(4, step - 4).toFixed(1));
    rect.setAttribute('height', bh.toFixed(1));
    rect.setAttribute('rx', '2');
    rect.setAttribute('fill', i === hourly.peak_hour ? 'var(--warn)' : 'var(--accent)');
    rect.setAttribute('opacity', i === hourly.peak_hour ? '0.92' : '0.78');
    const title = document.createElementNS(ns, 'title');
    const pTxt = typeof prev[i] === 'number' ? ` · 上周同期 ${prev[i].toFixed(2)} kWh` : '';
    title.textContent = `${String(i).padStart(2,'0')}:00–${String(i+1).padStart(2,'0')}:00：${v.toFixed(2)} kWh${pTxt}`;
    rect.append(title);
    svg.append(rect);
  });

  if (prev.length === 24) {
    const pPts = prev
      .map((v, i) => typeof v === 'number' ? `${(padL + i * step + step / 2).toFixed(1)},${y(v).toFixed(1)}` : null)
      .filter(Boolean);
    if (pPts.length > 1) {
      const pl = document.createElementNS(ns, 'polyline');
      pl.setAttribute('points', pPts.join(' '));
      pl.setAttribute('fill', 'none');
      pl.setAttribute('stroke', 'var(--muted)');
      pl.setAttribute('stroke-width', '1.8');
      pl.setAttribute('stroke-dasharray', '4 3');
      svg.append(pl);
    }
  }

  [0, 6, 12, 18, 23].forEach(h => {
    const lbl = document.createElementNS(ns, 'text');
    lbl.setAttribute('x', (padL + h * step + step / 2).toFixed(1));
    lbl.setAttribute('y', '172');
    lbl.setAttribute('text-anchor', 'middle');
    lbl.setAttribute('font-size', '10.5');
    lbl.setAttribute('fill', 'var(--muted)');
    lbl.setAttribute('font-family', 'var(--font-mono)');
    lbl.textContent = String(h).padStart(2, '0') + ':00';
    svg.append(lbl);
  });

  const wc = hourly.week_change;
  const note = wc && wc.hour !== undefined
    ? `实柱为当日实测，虚线为上周同期（${hourly.last_week_date || ''}）；差异最大时段 ${String(wc.hour).padStart(2,'0')}:00（${wc.delta_kwh >= 0 ? '+' : ''}${Number(wc.delta_kwh).toFixed(2)} kWh）`
    : '实柱为当日每小时实测购电（橙柱为当日最高小时）';
  wrap.append(svg, node('small', note));
  return wrap;
}

function labeled(labelText, input) {
  const el = node('label', labelText);
  el.append(input);
  return el;
}

function buildQuestionPanel(id, quickQuestions, plantId) {
  const panel = node('div', undefined, 'panel');
  const head = node('div', undefined, 'panel-head');
  head.append(node('h3', 'AI 证据问答'), node('small', '指标直查毫秒响应 · 开放问题自动走模型'));

  const form = node('form', undefined, 'form');
  const quick = node('div', undefined, 'quick');
  const q = node('textarea');
  q.placeholder = '点上方快捷问题，或输入想核查的指标、时段、电价或气温…';
  q.required = true; q.maxLength = 1000; q.rows = 2;

  const actionRow = node('div', undefined, 'row');
  const ask = node('button', '查看证据回答', 'primary');
  const forceLabel = node('label', undefined, 'check');
  const forceOnline = node('input');
  forceOnline.type = 'checkbox';
  forceLabel.append(forceOnline, document.createTextNode('强制走在线模型'));
  actionRow.append(ask, forceLabel);

  const answer = node('div');
  const presets = (Array.isArray(quickQuestions) && quickQuestions.length)
    ? quickQuestions
    : ['本次异常有哪些证据？', '同期能源费用是多少？', '同期综合能耗是多少？', '同期产量是多少？'];
  presets.forEach(text => {
    const b = node('button', text);
    b.type = 'button';
    b.onclick = () => { q.value = text; form.requestSubmit(); };
    quick.append(b);
  });

  form.append(quick, q, actionRow, answer);
  form.onsubmit = async event => {
    event.preventDefault();
    if (ask.disabled) return;
    ask.disabled = true;
    ask.textContent = '正在检索证据…';
    answer.replaceChildren(node('p', '正在按当前异常范围检索受控证据…', 'muted'));
    const t0 = performance.now();
    try {
      const result = await api('/api/v1/diagnostics/ask', {
        question: q.value,
        incident_id: id,
        plant_id: plantId || currentPlantId,
        prefer_local: !forceOnline.checked,
      });
      const elapsedMs = Math.max(1, Math.round(performance.now() - t0));
      const elapsedText = elapsedMs >= 1000 ? (elapsedMs / 1000).toFixed(2) + ' s' : elapsedMs + ' ms';
      const headMeta = node('div', undefined, 'row');
      headMeta.append(
        node('span', result.mode_label, 'badge badge-accent'),
        node('small', '耗时 ' + elapsedText, 'mono'),
      );
      answer.replaceChildren(headMeta, node('p', result.summary));
      (result.answer_metrics || []).forEach(metric => {
        const block = node('div', undefined, 'answer');
        block.append(
          node('strong', metric.label + '：' + metric.value.toLocaleString('zh-CN') + ' ' + metric.unit, 'mono'),
          node('p', '已引用 ' + metric.record_days + ' 天。' + metric.scope, 'muted'),
        );
        answer.append(block);
      });
      const groupedRows = new Map();
      const textClaims = [];
      result.claims.forEach(claim => {
        claim.citations.forEach(cite => {
          if (typeof cite.evidence_value === 'object' && cite.evidence_value !== null) {
            const fname = sourceLabel(cite.source_path);
            if (!groupedRows.has(fname)) groupedRows.set(fname, []);
            groupedRows.get(fname).push(cite.evidence_value);
          } else {
            textClaims.push({statement: claim.statement, cite});
          }
        });
      });
      groupedRows.forEach((rows, fname) => {
        if (rows.length <= 3) {
          const block = node('div', undefined, 'answer');
          block.append(table(rows), node('small', '来源：' + fname + ' · 共 ' + rows.length + ' 条', 'mono'));
          answer.append(block);
        } else {
          const det = node('details', undefined, 'ev-card');
          det.style.marginTop = '8px';
          const sum = node('summary');
          sum.append(node('span', `引用明细：${fname}（共 ${rows.length} 条记录）`));
          det.append(sum, table(rows));
          answer.append(det);
        }
      });
      textClaims.forEach(({statement, cite}) => {
        const block = node('div', undefined, 'answer');
        block.append(node('p', statement), node('small', '来源：' + sourceLabel(cite.source_path) + ' · ' + cite.record_key, 'mono'));
        answer.append(block);
      });
    } catch (error) {
      answer.replaceChildren(node('p', error.message));
    } finally {
      ask.disabled = false;
      ask.textContent = '查看证据回答';
    }
  };

  panel.append(head, form);
  return panel;
}

function buildFeedbackPanel(data, id) {
  const panel = node('div', undefined, 'panel');
  const recent = data.history[0];

  const head = node('div', undefined, 'panel-head');
  const draftBtn = node('button', '✨ AI 生成草稿并填入', 'ai-btn');
  draftBtn.type = 'button';
  draftBtn.id = 'ai-draft-btn';
  head.append(node('h3', '处理反馈'), draftBtn);

  const draftBanner = node('div', '', 'draft-banner');
  draftBanner.setAttribute('role', 'status');

  const form = node('form', undefined, 'form');
  const status = node('select');
  Object.entries(states).forEach(([key, label]) => {
    const o = node('option', label); o.value = key; status.append(o);
  });
  status.value = recent?.status || 'pending';

  const operator = node('input');
  operator.placeholder = '输入处理人姓名';
  operator.required = true; operator.maxLength = 80;
  operator.value = recent?.operator || savedOperator();

  const reason = node('textarea');
  reason.placeholder = '确认原因或判断依据（可点右上角「AI 生成草稿并填入」自动起草）';
  reason.maxLength = 2000; reason.rows = 5;
  reason.value = recent?.reason || '';

  const action = node('textarea');
  action.placeholder = '处理措施及现场核查计划（可由 AI 按受控证据起草后修改）';
  action.maxLength = 2000; action.rows = 5;
  action.value = recent?.action || '';

  const save = node('button', '保存处理反馈', 'primary');
  const validation = () => {
    reason.required = status.value !== 'pending';
    action.required = status.value === 'resolved';
  };
  status.onchange = validation;
  validation();

  draftBtn.onclick = async () => {
    if (draftBtn.disabled) return;
    draftBtn.disabled = true;
    draftBtn.textContent = '正在依据证据起草…';
    draftBanner.className = 'draft-banner show';
    draftBanner.textContent = '正在根据当前异常与同期记录生成排查草稿…';
    try {
      const qs = currentPlantId ? ('?plant_id=' + encodeURIComponent(currentPlantId)) : '';
      const draft = await api('/api/v1/diagnostics/' + id + '/draft' + qs, {});
      reason.value = draft.reason || '';
      action.value = draft.action || '';
      if (status.value === 'pending' && draft.suggested_status && draft.suggested_status !== 'resolved') {
        status.value = draft.suggested_status;
        validation();
      }
      [reason, action].forEach(el => {
        el.classList.remove('draft-flash');
        void el.offsetWidth;
        el.classList.add('draft-flash');
      });
      draftBanner.className = 'draft-banner show';
      draftBanner.textContent = `${draft.mode_label}（审计编号 ${draft.analysis_id.slice(0, 8)}）`;
      if (!operator.value.trim()) {
        operator.focus();
      } else {
        reason.focus();
      }
    } catch (error) {
      draftBanner.className = 'draft-banner show is-err';
      draftBanner.textContent = error.message;
    } finally {
      draftBtn.disabled = false;
      draftBtn.textContent = '✨ AI 生成草稿并填入';
    }
  };

  const row2 = node('div', undefined, 'form-row-2');
  row2.append(labeled('处理状态', status), labeled('处理人', operator));
  form.append(row2, labeled('确认原因 / 判断依据', reason), labeled('处理措施 / 结果', action), save);

  form.onsubmit = async event => {
    event.preventDefault();
    if (save.disabled) return;
    save.disabled = true;
    save.textContent = '正在保存…';
    try {
      rememberOperator(operator.value.trim());
      await api('/api/v1/diagnostics/' + id + '/feedback', {
        status: status.value,
        operator: operator.value,
        reason: reason.value,
        action: action.value,
        expected_revision: recent?.id || 0,
      });
      if (selected === id) { await show(id); await load(); }
      message('反馈已保存并写入本地审计库', true);
    } catch (error) {
      message(error.message, false);
    } finally {
      save.disabled = false;
      save.textContent = '保存处理反馈';
    }
  };

  panel.append(head, draftBanner, form);

  const histHead = node('div', undefined, 'row');
  histHead.style.marginTop = '6px';
  histHead.append(node('h3', '处理历史'), node('small', data.history.length + ' 条记录', 'mono'));
  panel.append(histHead);

  const histWrap = node('div', undefined, 'history-wrap');
  if (!data.history.length) {
    histWrap.append(node('p', '尚无处理记录', 'muted'));
  } else {
    data.history.forEach(h => {
      const block = node('div', undefined, 'history');
      const hTop = node('div', undefined, 'row');
      hTop.append(
        node('span', states[h.status] + ' · ' + h.operator, statusBadgeClass(h.status)),
        node('small', localTime(h.created_at), 'mono'),
      );
      block.append(
        hTop,
        node('p', '依据：' + (h.reason || '未填写')),
        node('p', '措施：' + (h.action || '未填写')),
      );
      histWrap.append(block);
    });
  }
  panel.append(histWrap);
  return panel;
}

function summarizeDaily(rows, trendMeta) {
  if (!rows.length) return '0 天';
  const field = trendMeta?.field || '综合能耗_tce';
  const unit = trendMeta?.unit || 'tce';
  const sumPrimary = rows.reduce((acc, r) => acc + (Number(r[field]) || 0), 0);
  let priced = 0, sumCost = 0;
  rows.forEach(r => {
    const raw = r['能源费用_元'] ?? r['参考电费_元'] ?? r['参考电锅炉成本_元'];
    if (raw !== null && raw !== undefined && raw !== '' && Number.isFinite(Number(raw))) {
      priced += 1; sumCost += Number(raw);
    }
  });
  const parts = [`${rows.length} 天`, `合计 ${sumPrimary.toLocaleString('zh-CN', {maximumFractionDigits:2})} ${unit}`];
  if (priced === rows.length && priced > 0) parts.push(`¥${Math.round(sumCost).toLocaleString('zh-CN')}`);
  else if (priced > 0) parts.push(`¥${Math.round(sumCost).toLocaleString('zh-CN')}（${priced}/${rows.length} 天有参考电价）`);
  else parts.push('参考电价缺失（未按 0 元计入）');
  return parts.join(' · ');
}

async function show(id) {
  selected = id;
  const version = ++detailVersion;
  document.querySelectorAll('.incident').forEach(b => b.classList.toggle('active', b.dataset.id === id));
  $('detail').replaceChildren(node('p', '正在读取异常证据与趋势…', 'muted'));
  try {
    const qs = new URLSearchParams();
    if (currentPlantId) qs.set('plant_id', currentPlantId);
    if (currentPlantId === 'OPSD_DE') qs.set('forecast', currentForecast);
    const data = await api('/api/v1/diagnostics/' + id + (qs.toString() ? '?' + qs : ''));
    if (version !== detailVersion) return;
    const item = data.incident, root = $('detail');
    root.replaceChildren();

    // 1. Hero Header + 3 KPI Facts
    const hero = node('div', undefined, 'detail-hero');
    const head = node('div', undefined, 'detail-head');
    const leftTitle = node('div');
    leftTitle.append(node('h2', item.workshop + ' · ' + item.metric));
    const sub = node('div', undefined, 'detail-sub');
    if (data.plant) {
      sub.append(node('span', data.plant.badge, 'badge ' + (data.plant.is_real ? 'badge-accent' : 'badge-muted')));
    }
    sub.append(
      node('span', item.event_date + '（' + (item.period === 'day' ? '日度' : '月度') + '）', 'mono'),
      node('span', '·'),
      node('span', '来源 ' + sourceLabel(item.evidence_source), 'mono'),
    );
    leftTitle.append(sub);

    const pills = node('div', undefined, 'inc-tags');
    pills.append(
      node('span', item.severity, item.severity === '需优先核查' ? 'badge badge-crit' : 'badge badge-warn'),
      node('span', item.direction, 'badge badge-accent'),
      node('span', states[data.history[0]?.status || 'pending'], statusBadgeClass(data.history[0]?.status || 'pending')),
    );
    head.append(leftTitle, pills);
    hero.append(head);

    const devText = item.deviation_pct !== null && item.deviation_pct !== undefined
      ? `相对基准 ${item.deviation_pct >= 0 ? '+' : ''}${item.deviation_pct}%（${item.direction}）`
      : (item.period === 'month' ? '月度环比触发突增预警' : '超出统计基准带');
    const expLabel = item.expected_label || (item.period === 'day' ? '车间基准均值' : '环比告警阈值');
    const sigVal = item.signal_label || (item.z_score === null ? '环比 > 25%' : `Z = ${item.z_score}`);
    const facts = node('div', undefined, 'facts');
    [
      ['实际观测值', `${item.value} ${item.unit}`, `当前异常${item.direction}`],
      [expLabel, `${item.expected} ${item.unit}`, '对照参考基线'],
      ['统计检测信号', sigVal, devText],
    ].forEach(([label, val, noteText]) => {
      const f = node('div', undefined, 'fact');
      f.append(node('span', label, 'fact-label'), node('b', val), node('span', noteText, 'fact-note'));
      facts.append(f);
    });
    hero.append(facts);
    root.append(hero);

    // 2. Trend SVG Chart (+ 24h Hourly Bar Chart when OPSD hourly data is present)
    if (data.hourly && Array.isArray(data.hourly.hours) && data.hourly.hours.length) {
      const chartsRow = node('div', undefined, 'charts-row');
      chartsRow.append(trendChart(data.trend, item, data.trend_meta), hourlyChart(data.hourly));
      root.append(chartsRow);
      const lead = data.hourly.attribution?.channels?.lead;
      if (lead) {
        const card = node('div', undefined, 'lead-card');
        const label = lead.label || lead.meter || '分表线索';
        const dKwh = typeof lead.delta_kwh === 'number' ? `${lead.delta_kwh >= 0 ? '+' : ''}${lead.delta_kwh.toFixed(2)} kWh` : '';
        card.append(
          node('b', '分表同步核查线索：'),
          document.createTextNode(`${label}（${dKwh}）在同日同步变化；仅作排查线索，不替代现场检修确认。`),
        );
        root.append(card);
      }
    } else {
      root.append(trendChart(data.trend, item, data.trend_meta));
    }

    // 3. Action Grid: AI Evidence Q&A + Feedback Form
    const actionGrid = node('div', undefined, 'action-grid');
    actionGrid.append(
      buildQuestionPanel(id, data.quick_questions, item.plant_id || currentPlantId),
      buildFeedbackPanel(data, id),
    );
    root.append(actionGrid);

    // 4. Evidence Tables & Checklist
    const evBox = node('div', undefined, 'evidence-box');

    const evPrimary = node('details', undefined, 'ev-card');
    evPrimary.open = true;
    const sum1 = node('summary');
    sum1.append(node('span', `异常原始证据（${data.evidence.length} 条）`));
    evPrimary.append(sum1, table(data.evidence));
    evBox.append(evPrimary);

    const evDaily = node('details', undefined, 'ev-card');
    evDaily.open = data.daily_context.length <= 5;
    const sum2 = node('summary');
    sum2.append(node('span', `同期能耗明细（${summarizeDaily(data.daily_context, data.trend_meta)}）`));
    evDaily.append(sum2, table(data.daily_context));
    evBox.append(evDaily);

    if (Array.isArray(data.meters) && data.meters.length) {
      const evMeters = node('details', undefined, 'ev-card');
      evMeters.open = false;
      const sumM = node('summary');
      sumM.append(node('span', `车间重点实测设备表计排名（${data.meters.length} 台）`));
      evMeters.append(sumM, table(data.meters));
      evBox.append(evMeters);
    }

    const checks = node('ul', undefined, 'checklist-chips');
    data.checklist.forEach((text, idx) => checks.append(node('li', `核查 ${idx + 1}：${text}`)));
    evBox.append(checks, node('p', data.boundary, 'boundary-note'));
    root.append(evBox);
  } catch (error) {
    if (version === detailVersion) $('detail').replaceChildren(node('p', error.message));
  }
}

$('filters').onsubmit = event => {
  event.preventDefault();
  if ($('from').value && $('to').value && $('from').value > $('to').value) {
    message('起始日期不能晚于结束日期');
    return;
  }
  if ($('forecast') && currentPlantId === 'OPSD_DE') {
    currentForecast = $('forecast').value === 'auto' ? 'auto' : 'baseline';
  }
  message(); offset = 0; clearDetail(); captureFilters(); load();
};
if ($('forecast')) {
  $('forecast').onchange = () => {
    switchPlant(currentPlantId, true, $('forecast').value);
  };
}
$('clear').onclick = () => { $('filters').reset(); if ($('forecast')) $('forecast').value = currentForecast; $('filters').requestSubmit(); };
$('refresh').onclick = async () => { message(); await load(); if (selected) await show(selected); };
$('prev').onclick = () => { offset = Math.max(0, offset - 50); clearDetail(); load(); };
$('next').onclick = () => { offset += 50; clearDetail(); load(); };
captureFilters();
load();

document.documentElement.dataset.plantReady = 'true';

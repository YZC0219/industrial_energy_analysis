// Rendering only. All business measures, thresholds and comparison windows come from Python.
export const esc = value => String(value ?? '').replace(/[&<>"']/g, c => (
  {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]
));
export function num(value, digits=2, signed=false) {
  if (value == null) return '—';
  return value.toLocaleString('zh-CN', {minimumFractionDigits:digits, maximumFractionDigits:digits,
    signDisplay:signed ? 'exceptZero' : 'auto'});
}
export const period = event => event.period === 'month' ? event.event_date.slice(0,7) : event.event_date;
export const span = item => item.start === item.end ? item.start : item.start + ' 至 ' + item.end;

function table(head, rows, type='') {
  return `<div class="table-wrap ${type}" tabindex="0"><table><thead><tr>${head.map(h =>
    `<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(row =>
    `<tr>${row.map(x => `<td>${esc(x)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

// The entire series is keyboard navigable with a single tab stop.
function chart(labels, values, details, split=0, stops=[], second=null) {
  const last=labels.length-1, max=Math.max(1, ...values, ...(second || []));
  const x=i=>46+i*458/last, y=v=>174-v*154/max;
  const points=(list, start, end, stroke)=>`<polyline fill="none" stroke="var(--${stroke})"
    stroke-width="2.7" stroke-linejoin="round" stroke-linecap="round"
    points="${list.slice(start,end).map((v,i)=>x(i+start)+','+y(v)).join(' ')}"/>`;
  const ticks=[...new Set([0, Math.round(last/3), Math.round(last*2/3), last])];
  return `<svg class="chart" viewBox="0 0 540 207" role="slider" tabindex="0"
    aria-label="趋势图，按左右键逐点查看" aria-valuemin="0" aria-valuemax="${last}"
    aria-valuenow="${last}" aria-valuetext="${esc(details[last])}">
    ${split ? `<rect x="${x(split-.5)}" y="10" width="${508-x(split-.5)}" height="164" fill="var(--shade)"/>` : ''}
    ${[0,.5,1].map(v=>`<line class="grid" x1="46" x2="506" y1="${y(v*max)}" y2="${y(v*max)}"/>
      <text x="39" y="${y(v*max)+4}" text-anchor="end">${num(v*max,max<10?1:0)}</text>`).join('')}
    ${ticks.map(i=>`<text text-anchor="middle" x="${x(i)}" y="197">${esc(labels[i])}</text>`).join('')}
    ${split ? points(values,0,split,'ghost') : ''}
    ${second ? points(second,0,values.length,'ghost') : ''}
    ${points(values, Math.max(split-1,0), values.length,'chart')}
    ${stops.map(i=>`<circle cx="${x(i)}" cy="${y(values[i])}" r="4" fill="var(--warn)"/>`).join('')}
    <circle class="pick" cx="${x(last)}" cy="${y(values[last])}" r="5" fill="var(--chart)" stroke="var(--surface)" stroke-width="2"/>
    ${details.map((d,i)=>`<rect class="point" data-index="${i}" data-detail="${esc(d)}"
      data-x="${x(i)}" data-y="${y(values[i])}" x="${x(i-.5)}" y="9" width="${458/last}" height="167"/>`).join('')}
    </svg><p class="chart-detail">${esc(details[last])}</p>`;
}

export function enableCharts(root) {
  for (const svg of root.querySelectorAll('svg.chart')) {
    const points = svg.querySelectorAll('.point'), marker = svg.querySelector('.pick');
    function pick(rect) {
      const {index, detail, x, y} = rect.dataset;
      marker.setAttribute('cx',x);
      marker.setAttribute('cy',y);
      svg.setAttribute('aria-valuenow',index);
      svg.setAttribute('aria-valuetext',detail);
      svg.nextElementSibling.textContent = detail;
    }
    svg.addEventListener('pointerover', e=>{ if(e.target.matches('.point')) pick(e.target); });
    svg.addEventListener('keydown', e=>{
      const index = Number(svg.getAttribute('aria-valuenow'));
      const next = {ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:points.length-1}[e.key];
      if(next != null) {e.preventDefault(); if(points[next]) pick(points[next]);}
    });
  }
}

function meter(label,value,denom) {
  return `<div class="meter"><div class="spread"><span>${label}</span><b>${num(value,2,true)} tce</b></div>
    <svg aria-hidden="true"><rect width="100%" height="7" rx="3" fill="var(--track)"/>
    <rect width="${Math.abs(value)*100/denom}%" height="7" rx="3" fill="var(--${value>0?'warn':'chart'})"/></svg></div>`;
}

export function comparison(before,after) {
  const rows=[['综合能耗 · tce','energy_tce',3],['产量 · '+after.unit,'quantity',3],
    ['单耗 · kgce/'+after.unit,'intensity_kgce',4],['能源费用 · 元','cost_yuan',2],
    ['停产日 · 天','shutdown_days',0]];
  return table(['指标',span(before),span(after)],rows.map(([label,key,d])=>[label,num(before[key],d),num(after[key],d)]),'periods');
}

export function breakdown(snapshot) {
  const a=snapshot.analysis, event=snapshot.incident, monthly=event.period==='month';
  if(!a) return '<div class="block">本条预警暂不能分解。请核对原始计量、日历覆盖及车间标识。</div>';
  const {before,after,trend}=a;
  const denom=Math.abs(a.quantity_effect_tce)+Math.abs(a.intensity_effect_tce) || 1;
  const labels=trend.map(p=>p.day.slice(5)), values=trend.map(p=>p.energy_tce);
  const desc=trend.map(p=>`${p.day}　${num(p.energy_tce,3)} tce　${num(p.cost_yuan)} 元${p.production_day===false?'　停产日':''}`);
  const stops=trend.flatMap((p,i)=>p.production_day===false?[i]:[]);
  const signal=monthly ? `${num(event.value,2,true)}%` : `${num(event.z_score)}σ`;
  const compare=monthly ? `${num(before.energy_tce,3)} → ${num(after.energy_tce,3)} tce` :
    `当日单耗 ${num(event.value,4)} kgce/${esc(after.unit)}`;
  return `<div class="board">
    <div class="panel chart-panel">
      <div class="spread"><h3>${monthly?'月度能耗环比':'单耗偏离车间均值'}</h3>
      <span class="chip alert">${monthly?'阈值 25%':'阈值 2σ'}</span></div>
      <div class="line"><strong class="big warm">${signal}</strong><span>${compare}</span></div>
      <div class="legend"><span><i class="prior"></i>${monthly?'上月':'前 28 天'}</span>
        <span><i></i>${monthly?'本月':'预警日'}</span>
        ${stops.length?'<span><i class="stop"></i>停产日</span>':''}<span>日能耗 · tce</span></div>
      ${chart(labels,values,desc,before.days,stops)}
    </div>
    <div class="panel">
      <h3>${monthly?'较上月':'较前 28 天日均'}的能耗变化</h3>
      <strong class="big">${num(a.delta_tce,2,true)} <em>tce</em></strong>
      ${meter('产量变化影响',a.quantity_effect_tce,denom)}
      ${meter('单耗变化影响',a.intensity_effect_tce,denom)}
      <div class="advice"><b>建议先查什么</b><p>${esc(a.advice)}</p></div>
    </div></div>
    <div class="block"><div class="spread"><h2>两期对照</h2><span class="muted">${esc(after.process)} · ${esc(after.unit)}</span></div>
      ${comparison(before,after)}
      <details><summary>分解方法与证据范围</summary>
        <p>先用基期单耗计算产量变化的影响，再用本期产量计算单耗变化的影响。条长按两项绝对值之和缩放，数值保留正负。两项按未舍入值相加等于能耗变化。</p>
        <p>${monthly?'比较相邻两个完整自然月。':'上表列出前 28 天合计，分解时将其折算为日均。原始预警仍由 Q16 的车间均值和标准差判定。'}停产日沿用 Q28 标记。拆解结果不能直接证明故障原因。</p>
      </details></div>`;
}

export function prediction(forecast,gap) {
  if (!forecast) return `<p class="notice alert">${esc(gap || '缺少连续历史记录')}。需要截止日及此前共 35 个完整日。</p>`;
  const f=forecast, days=f.days;
  return `<div class="board">
    <div class="panel chart-panel"><h3>未来 7 天综合能耗估计</h3>
      <strong class="big">${num(f.energy_tce)} <em>tce</em></strong>
      ${chart(days.map(p=>p.day.slice(5)), days.map(p=>p.energy_tce),
        days.map(p=>`${p.day}　${num(p.energy_tce,3)} tce　${num(p.cost_yuan)} 元`))}
    </div>
    <div class="panel"><h3>未来 7 天能源费用估计</h3>
      <strong class="big">${num(f.cost_yuan/10000)} <em>万元</em></strong>
      <div class="advice"><b>前一周回测 · 日均绝对误差</b>
      <p>能耗 ${num(f.validation_mae.energy_tce,3)} tce<br>费用 ${num(f.validation_mae.cost_yuan)} 元</p></div>
      <p class="muted">截至 ${esc(f.as_of)}，分别取最近 4 个相同星期几的日能耗、费用中位数。未计入未来排产、天气和调价。</p>
    </div></div>
    <div class="block"><h2>逐日预测</h2>${table(['日期','综合能耗 · tce','能源费用 · 元'],
      days.map(p=>[p.day,num(p.energy_tce,3),num(p.cost_yuan)]))}</div>`;
}

export function schedule(result) {
  const r=result;
  return `<h3>${esc(r.day)} · 电费试算</h3><strong class="big cool">${num(r.scenario_difference_yuan)} <em>元 · 方案差额</em></strong>
    <p>原计划 ${num(r.baseline_cost_yuan)} 元，建议方案 ${num(r.optimized_cost_yuan)} 元。</p>
    <div class="legend"><span><i class="prior"></i>原计划</span><span><i></i>建议方案</span><span>负荷 · kW</span></div>
    ${chart(r.prices.map((p,i)=>i+':00'),r.proposed_kw,
      r.prices.map((p,i)=>`${i}:00　${num(r.baseline_kw[i])} → ${num(r.proposed_kw[i])} kW`),0,[],r.baseline_kw)}
    <p>日产量保持 ${num(r.production)} ${esc(r.unit)}。${esc(r.assumptions)}</p>
    <p class="muted">输入依据　${esc(r.source)}</p>
    <details><summary>查看 24 小时建议</summary>
    ${table(['时刻','元/kWh','原产量','建议产量','预计基础 kW','建议 kW'],r.prices.map((p,i)=>
      [i+':00',num(p,3),num(r.baseline_units[i]),num(r.proposed_units[i]),num(r.base_kw[i]),num(r.proposed_kw[i])]))}</details>`;
}

export function reviewed(review) {
  const r=review, sign=r.result;
  return `<h3>按产量调整的能耗差额</h3>
    <strong class="big ${sign==='higher'?'warm':'cool'}">${num(r.adjusted_difference_tce,6,true)} <em>tce</em></strong>
    <p>${{higher:'单耗上升，需继续排查。',lower:'单耗下降。',unchanged:'未见单耗变化。'}[sign]}${esc(r.boundary)}</p>
    ${comparison(r.before,r.after)}`;
}

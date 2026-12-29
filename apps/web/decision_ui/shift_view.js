import {t, hh, windowLabel} from './locale.js';
import {num, esc} from './evidence.js';
import {periodMarkup} from './period_view.js';
import {models} from './model_review.js';

const why = {
  flex:t('可调量不足','Flexibility'),
  ceiling:t('超过上限','Power cap'),
  idle:t('停机量过大','Idle load')
};
const reasons = (plan,h) => plan.review ?
  Object.keys(why).filter(key=>plan.review[key].includes(h)) : null;
const rate = p => '¥'+num(p,4);
const delta = (p,h) => +(p.adjusted_kwh[h]-p.hourly_kwh[h]).toFixed(6);
const hours = Array.from({length:24},(_,h)=>h);

function csv(plan) {
  const limits = plan.limits;
  const head = ['site','date_utc','mode','model','forecast_as_of','price_source','flex_pct','reserve','block_hours',
    'ceiling_kw','idle_kw','idle_start','idle_end','hour_utc','price_cny_per_kwh','forecast_kwh',
    'adjusted_kwh','change_kwh','review','day_before_cny','day_after_cny','day_saving_cny',
    'day_shift_saving_cny','day_idle_saving_cny','day_shifted_kwh','day_saved_kwh'];
  const rows = hours.map(h=>[
    plan.site,plan.date_utc,plan.mode,plan.model,plan.forecast_as_of,plan.price_source,limits.flex_pct,
    Number(limits.reserve),limits.block_hours,plan.ceiling_kw,limits.idle_kw,limits.idle_start,limits.idle_end,
    h,plan.prices_yuan_per_kwh[h],plan.hourly_kwh[h],plan.adjusted_kwh[h],delta(plan,h),
    reasons(plan,h)?.join('|') ?? 'unavailable',
    // Daily totals only once, so column sums stay meaningful.
    ...(!h ? [plan.before_yuan,plan.after_yuan,plan.saving_yuan,plan.shift_saving_yuan,
      plan.idle_saving_yuan,plan.shifted_kwh,plan.saved_kwh] : Array(7).fill(''))
  ]);
  const content = [head,...rows].map(r=>r.join(',')).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff'+content],{type:'text/csv;charset=utf-8'}));
  a.download = `EnergyTrace-${plan.site}-${plan.date_utc}-${plan.mode}-shift-UTC.csv`;
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),2000);
}

function chart(plot,p,initialHour) {
  const hint = plot.nextElementSibling;
  let width, left, step, hover = initialHour ?? p.hourly_kwh.indexOf(p.peak_before_kw);
  const prices = p.prices_yuan_per_kwh;
  const peak = p.peak_before_kw || 1;
  const top = Math.max(...prices) || 1;
  const x = h=>left+(h+.5)*step;
  const y = k=>136-112*k/peak;
  const line = values=>values.map((v,h)=>`${x(h)},${y(v)}`).join(' ');
  function inspect(h) {
    if (!step) return;
    hover = Math.max(0,Math.min(23,h));
    plot.querySelector('#shiftCursor').setAttribute('x',x(hover)-step/2);
    const text = `${windowLabel(hover)} UTC   ·   ${rate(prices[hover])}/kWh   ·   ${num(p.hourly_kwh[hover],3)} → ${num(p.adjusted_kwh[hover],3)} kWh   (${num(delta(p,hover),3,true)})`;
    hint.textContent = text;
    plot.setAttribute('aria-valuenow',hover);
    plot.setAttribute('aria-valuetext',text);
  }
  function draw() {
    width = plot.clientWidth;
    if (!width) return;
    left = width < 460 ? 40 : 54;
    step = (width-left-6)/24;
    const ticks = width < 480 ? 6 : 3;
    const label = (x,y,value,anchor='end')=>`<text x="${x}" y="${y}" text-anchor="${anchor}">${value}</text>`;
    const grid = y=>`<path d="M${left},${y} H${width-6}" stroke="var(--rule)"/>`;
    const bars = hours.map(h=>{
      const height = prices[h]/top*50;
      const sep = h && !(h%p.limits.block_hours) ?
        `<path d="M${x(h)-step/2} 18 V211" stroke="var(--ghost)" stroke-dasharray="2 4"/>`:'';
      return `${sep}<rect x="${x(h)-step*.37}" y="${211-height}" width="${step*.74}" height="${height}" rx="1.5" fill="var(--warn)" opacity=".7"/>
        ${h%ticks ? '' : label(x(h),229,hh(h).slice(0,2),'middle')}`;
    }).join('');
    plot.innerHTML = `<svg width="100%" height="235" aria-hidden="true">
      ${label(left-6,12,'kWh')}${label(left-6,28,num(peak,peak<10?1:0))}
      ${label(left-6,84,num(peak/2,1))}${label(left-6,140,0)}
      ${label(left-6,162,'¥/kWh')}${label(left-6,176,num(top,2))}${label(left-6,214,0)}${label(left-6,229,'UTC')}
      ${grid(24)}${grid(80)}${grid(136)}${grid(211)}${bars}
      <rect id="shiftCursor" width="${step}" height="197" y="16" fill="var(--primary)" opacity=".11"/>
      <path d="M${x(0)},136 L${line(p.adjusted_kwh)} L${x(23)},136Z" fill="var(--chart)" opacity=".08"/>
      <polyline points="${line(p.hourly_kwh)}" stroke="var(--compare)" stroke-width="2" fill="none" stroke-dasharray="5 4"/>
      <polyline points="${line(p.adjusted_kwh)}" stroke="var(--chart)" stroke-width="2.5" stroke-linejoin="round" fill="none"/>
      ${p.adjusted_kwh.map((v,h)=>`<circle cx="${x(h)}" cy="${y(v)}" r="2.6" fill="var(--chart)"/>`).join('')}
    </svg>`;
    inspect(hover);
  }
  plot.onpointerdown = plot.onpointermove = e=>inspect(Math.floor((e.clientX-plot.getBoundingClientRect().left-left)/step));
  plot.onkeydown = e=>{
    const keys = {ArrowLeft:hover-1, ArrowRight:hover+1, Home:0, End:23};
    if (Object.hasOwn(keys,e.key)) { e.preventDefault(); inspect(keys[e.key]); }
  };
  const observer = new ResizeObserver(draw);
  observer.observe(plot);
  draw();
  return ()=>observer.disconnect();
}

function table(head,body,id) {
  return `<div class="table-wrap" tabindex="0"><table id="${id}"><thead><tr>
    ${head.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead>
    <tbody>${body.map(row=>`<tr>${row.map(x=>`<td>${x}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

function comparison(p) {
  if (!p.comparison) return '';
  const buffered = t('留余量','Buffered'), regular = t('常规','Standard');
  const label = p.limits.reserve ? regular : buffered;
  const {review_count:n, saving_yuan:amount} = p.comparison;
  const checked = n == null ? '' : t(`，需复核 ${n} 小时`,`, ${n} h to review`);
  return `<p class="shift-alternative">${t(`同为 10%，${label}方案预计省 ¥${num(amount)}${checked}。`,
    `${label} at 10% would save ¥${num(amount)}${checked}.`)}</p>`;
}

function replay(p) {
  const r = p.replay;
  const heading = t('上周同日对比','Same weekday last week');
  if (!r) return `<p class="shift-alternative" id="shiftReplay">${heading} · ${t('有缺失或插补，暂不比较。','Missing or estimated readings. Comparison unavailable.')}</p>`;
  const energy = r.difference_kwh === 0 ? t('电量差','Energy difference') : r.difference_kwh < 0 ? t('多购','More energy') : t('少购','Less energy');
  const cost = r.difference_yuan === 0 ? t('电费差','Bill difference') : r.difference_yuan < 0 ? t('多付','Higher cost') : t('少付','Lower cost');
  return `<details id="shiftReplay">
    <summary>${heading} · ${energy} ${num(Math.abs(r.difference_kwh),3)} kWh · ${cost} ¥${num(Math.abs(r.difference_yuan))}</summary>
    <p>${esc(r.prior)} · ${num(r.before_kwh,3)} kWh → ${esc(p.date_utc)} · ${num(r.after_kwh,3)} kWh</p>
    <p>${t('两天都按方案的 24 个电价计算。公开读数缺少执行记录，这个差额不计入实际收益。','Both bills use the same 24 scenario rates. The public readings have no execution log, so this difference earns no savings credit.')}</p>
  </details>`;
}

function details(p) {
  const prices = p.prices_yuan_per_kwh;
  const transfers = p.moves.map(([a,b,v])=>[windowLabel(a),windowLabel(b),num(v,6),rate(prices[a]),rate(prices[b])]);
  const hourly = hours.map(h=>[windowLabel(h), rate(prices[h]), num(p.hourly_kwh[h],6),
    num(p.adjusted_kwh[h],6),num(delta(p,h),6,true),reasons(p,h)?.map(k=>why[k]).join(' · ') || (p.review?'—':t('无实测核对','Unavailable'))]);
  const count = p.review_count;
  const review = p.review == null ?
    t('当日实测缺失或有插补，无法核对。','Missing or estimated readings prevent a retrospective check.') :
    count ? t(`按当天实测复核，${count} 个小时需要调整。`,`Against actual readings, ${count} hours need revision.`) :
      t('按当天实测复核，各小时均满足试算约束。','The proposed changes fit the measured hours under these assumptions.');
  const reason = p.review ? Object.keys(why).filter(k=>p.review[k].length).map(k=>`
    <p><strong>${why[k]}</strong> · ${p.review[k].map(hh).join(' / ')}</p>`).join('') : '';
  return `
    <details id="shiftCheck" class="${count===0?'ok':'check'}">
      <summary>${review}</summary>
      <p>${t('把计划的增减量加到当天实测上，逐小时检查可调量、停机量和功率上限。实测只用于事后核对。下列时间为 UTC 起点。','Apply the frozen changes to measured demand and check flexibility, shutdown and cap. Measurements are used only for this review. Times are UTC hour starts.')}</p>
      ${reason}
    </details>
    ${comparison(p)}
    ${replay(p)}
    ${periodMarkup(p.can_write && p.plan_token)}
    ${transfers.length?`<details><summary>${t('逐笔移峰','Transfers')} · ${transfers.length}</summary>
      ${table([t('移出时段','From')+' UTC', t('移入时段','To')+' UTC','kWh',t('移出价','From')+' /kWh',t('移入价','To')+' /kWh'],transfers,'shiftMoves')}</details>`:''}
    <details><summary>${t('24 小时用电计划与复核','24-hour schedule and checks')}</summary>
      ${table(['UTC', t('电价','Price')+' /kWh',t('预测','Forecast')+' kWh',t('调整后','Planned')+' kWh','Δ kWh',t('复核','Check')],hourly,'shiftHours')}</details>
    <details><summary>${t('计算方法与数据来源','Method and sources')}</summary>
      <p>${t(`${esc(p.forecast_as_of)} 选定的${models[p.model]}给出全天预测。按此前四个相同星期几各小时的购电量占比分配到 24 小时。`,
        `The ${models[p.model]} forecast as of ${esc(p.forecast_as_of)} is split into hours using the pooled shape of four prior matching weekdays.`)}</p>
      <p>${t('先扣除可停负荷，再按剩余负荷的可调比例在各段内低价多用、高价少用。停机时段不接收移入量。小时平均功率上限取预测峰值与所填上限的较小值。电费按逐小时购电量乘单价后汇总到分。','Deduct idle load first. Within each window, shift the flexible share of the remainder to cheaper hours. No refill during shutdown. Hourly mean power is capped at the lower of the forecast peak and any user limit. Each bill is summed before rounding to cents.')}</p>
      <p>${t('选择留余量时，各小时的可调量还受前四个参考日的最低负荷限制。移入量最多为功率上限扣除该小时历史最高负荷后的剩余空间。','With a buffer, the four reference days’ lowest demand also limits flexibility. Incoming energy fits the remaining headroom above their highest load for that hour.')}</p>
      <p>${p.price_source==='custom'?t('采用本次输入的 24 个电价。','Uses the 24 prices supplied for this estimate.'):
        t('德国电表匹配同日奥地利日前报价。参考价为 max(0.02, 欧元/MWh ÷ 1000 + 0.10) × 7.80 元/kWh，保留四位小数。','German meters paired with Austrian day-ahead quotes. Reference price = max(0.02, EUR/MWh ÷ 1000 + 0.10) × 7.80 CNY/kWh, rounded to four decimals.')}</p>
      <p>${t('历史情景只计算购电费。未计需量费、启停费用和生产约束。执行前需要核实设备工况。','Historical energy charge only. Check equipment limits, production constraints, start-up and demand charges before acting.')}</p>
      <p><a href="https://data.open-power-system-data.org/household_data/2020-04-15/" target="_blank" rel="noopener noreferrer">OPSD Household Data ↗</a> ·
        <a href="https://data.open-power-system-data.org/time_series/2020-10-06/" target="_blank" rel="noopener noreferrer">OPSD Time series · ENTSO-E ↗</a></p>
    </details>`;
}

export function renderPlan(container, p) {
  const lim = p.limits, gain = p.saving_yuan, peak = p.peak_after_kw;
  const primary = gain < 0 ? t('预计增支','Extra cost') : t('预计少付','Est. savings');
  const source = p.price_source === 'custom' ? t('自定义电价','Custom rates') : t('奥地利日前参考价','Austrian day-ahead reference');
  const stop = lim.idle_kw ? t(`假设 ${hh(lim.idle_start)}–${hh(lim.idle_end)} 可停 ${lim.idle_kw} kW`,
    `Assume ${lim.idle_kw} kW off ${hh(lim.idle_start)}–${hh(lim.idle_end)}`) : t('仅移峰，全天电量不变','Shifting only, same daily energy');
  const biggest = p.moves.reduce((top,m)=>!top || m[2]>top[2] ? m : top, null);
  const action = biggest ? t(`最大一笔从 ${hh(biggest[0])} 移至 ${hh(biggest[1])}，转移 ${num(biggest[2],3)} kWh。`,
    `Largest transfer is ${num(biggest[2],3)} kWh from ${hh(biggest[0])} to ${hh(biggest[1])} UTC.`) :
      t('按当前电价与约束，无需跨小时移峰。','No transfer is needed at these rates and limits.');
  container.innerHTML = `
    <p class="shift-assumptions">${source} · ${t('历史试算','Historical scenario')} · UTC · ${t(`每 ${lim.block_hours} 小时一段`,`${lim.block_hours} h windows`)} · ${lim.reserve ? t('按前四周留余量 · ','Four-week buffer · ') : ''}${stop}</p>
    <div class="shift-totals" aria-live="polite">
      <div><span>${primary}</span><b id="shiftSaving" class="${gain<0?'extra':''}">¥${num(Math.abs(gain))}</b>
        <small>¥${num(p.before_yuan)} → ¥${num(p.after_yuan)}</small></div>
      <div><span>${t('移峰电量','Energy shifted')}</span><b>${num(p.shifted_kwh,3)} <em>kWh</em></b>
        <small>${p.shift_saving_yuan<0?t('移峰增支','Extra cost'):t('移峰省费','Shift savings')} <span>¥${num(Math.abs(p.shift_saving_yuan))}</span></small></div>
      <div><span>${t('预计少购','Energy avoided')}</span><b id="shiftSaved">${num(p.saved_kwh,3)} <em>kWh</em></b>
        <small>${t('停机省费','Idle savings')} ¥${num(p.idle_saving_yuan)}</small></div>
      <div><span>${t('调整后峰值','Planned peak')}</span><b>${num(peak)} <em>kW</em></b>
        <small>${t('预测','Forecast')} ${num(p.peak_before_kw)} kW</small></div>
    </div>
    <div class="shift-body">
      <div class="spread"><h2>${t('逐时购电与电价','Hourly imports and prices')}</h2>
        <div class="shift-tools"><button type="button" class="secondary" id="shiftExport">${t('导出方案 ↓','Export CSV ↓')}</button></div></div>
      <p class="shift-action">${action} ${t('全天','Day')} ${num(p.forecast_kwh,3)} → ${num(p.adjusted_total_kwh,3)} kWh</p>
      <div class="plot-key"><span class="ref">${t('预测','Forecast')}</span><span class="actual">${t('调整后','Planned')}</span>
        <span class="shift-price">${t('电价','Price')}</span><span>${t('竖虚线为分段边界','Vertical lines separate windows')}</span></div>
      <div id="shiftPlot" class="meter-plot" role="slider" tabindex="0" aria-valuemin="0" aria-valuemax="23" aria-valuenow="0"
        aria-label="${t('小时方案，左右方向键查看','Hourly plan. Use left and right arrows.')}"></div>
      <p class="point-note"></p>
      ${details(p)}
    </div>`;
  container.querySelector('#shiftExport').onclick = ()=>csv(p);
  return chart(container.querySelector('#shiftPlot'),p,biggest?.[0]);
}

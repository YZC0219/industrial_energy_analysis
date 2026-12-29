// The meter API and review ledger supply the energy values.
import {num} from './evidence.js';

import {t, hh as hour} from './locale.js';
const shortDay = day => day.date_utc.slice(5).replace('-', '/');
const month = day => day.date_utc.slice(2, 7).replace('-', '/');
const fmt = n => n == null ? '—' : num(n, 3);
const color = key => 'var(--' + key + ')';

function line(values, x, y, ink, dashed=false) {
  let path = '';
  const points = [];
  values.forEach((v, i) => {
    if (v == null) return;
    path += (values[i-1] == null ? 'M' : 'L') + x(i) + ',' + y(v);
    if (values[i-1] == null && values[i+1] == null)
      points.push(`<circle cx="${x(i)}" cy="${y(v)}" r="2.8" fill="${ink}"/>`);
  });
  return `<path d="${path}" stroke="${ink}" stroke-width="${dashed ? 1.8 : 2.4}"
    ${dashed ? 'stroke-dasharray="5 4"' : ''} fill="none" stroke-linejoin="round"/>` + points.join('');
}

function scale(peak) {
  const rough = Math.max(peak, .001) / 4;
  const base = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find(n => n * base >= rough) * base;
  return Array.from({length:5}, (_, i) => i * step);
}

function draw(box, actual, reference, labels, initial, describe, select, marks, span) {
  const bars = !select;
  const width = Math.max(200, Math.floor(box.getBoundingClientRect().width));
  const height = bars ? 185 : width < 500 ? 200 : 222;
  const ticks = scale(Math.max(...actual, ...reference));
  const precision = Math.min(5, Math.max(0, 1 - Math.floor(Math.log10(ticks[1]))));
  const axis = ticks.map(n => Number(n.toFixed(precision)).toLocaleString('en-US', {maximumFractionDigits:5}));
  const left = 11 + 7 * Math.max(...axis.map(s => s.length)), right = width - 20;
  const top = 14, floor = height - 27;
  const count = actual.length;
  const stride = (right-left) / (bars ? count : count-1);
  const x = i => +(left + (i+(bars ? .5 : 0))*stride).toFixed(2);
  const y = v => +(floor-(floor-top)*v/ticks[4]).toFixed(2);
  const base = ticks.map((tick, i) => `
    <line x1="${left}" x2="${right}" y1="${y(tick)}" y2="${y(tick)}" stroke="var(--rule)"/>
    <text x="${left-8}" y="${y(tick)+4}" text-anchor="end">${axis[i]}</text>`).join('');
  const nLabels = Math.min(count, Math.max(3, Math.floor((right-left)/78)+1), 9);
  const xLabels = Array.from({length:nLabels}, (_, i) => {
    const index = Math.round(i*(count-1)/(nLabels-1));
    return `<text x="${x(index)}" y="${height-5}" text-anchor="middle">${labels[index]}</text>`;
  }).join('');
  const shape = bars ? actual.map((v, i) => {
    const w = stride*.68;
    const mark = marks[i] ? `<path d="M${x(i)-3},${floor+3}h6" stroke="var(--warn)" stroke-width="3"/>` : '';
    return `<rect x="${x(i)-w/2}" y="${y(v)}" width="${w}" height="${floor-y(v)}" rx="2" fill="var(--chart)"/>${mark}`;
  }).join('') : line(actual, x, y, color('chart'));
  const symbols = bars ? '' : marks.map((m, i) => {
    if (m === 'unavailable') return `<path d="M${x(i)-3},${floor-3}l6,6m0,-6l-6,6" stroke="var(--sub)" stroke-width="2"/>`;
    if (m !== 'high' && m !== 'low') return '';
    const yy = y(actual[i]);
    return m === 'high'
      ? `<circle cx="${x(i)}" cy="${yy}" r="4" fill="var(--surface)" stroke="var(--warn)" stroke-width="2.5"/>`
      : `<path d="M${x(i)},${yy-5}l5,5 -5,5 -5,-5Z" fill="var(--blue)" stroke="var(--surface)"/>`;
  }).join('');
  const guide = bars ? '' : `<line x1="${x(initial)}" x2="${x(initial)}" y1="${top}" y2="${floor}" stroke="var(--sub)" stroke-dasharray="3 4"/>`;
  const pin = !bars && actual[initial] != null
    ? `<circle cx="${x(initial)}" cy="${y(actual[initial])}" r="6" stroke="var(--surface)" stroke-width="2" fill="var(--ink)"/>` : '';
  const shade = span ? `<rect class="review-hours" x="${x(span.start_hour)-stride/2}" y="${top}"
    width="${stride*(span.end_hour-span.start_hour)}" height="${floor-top}"
    fill="var(--blue)" fill-opacity=".09" stroke="var(--blue)" stroke-dasharray="3 4"/>` : '';
  box.innerHTML = `<svg aria-hidden="true" width="100%" height="${height}" viewBox="0 0 ${width} ${height}">
    ${base}${shade}${xLabels}${guide}${shape}${line(reference, x, y, color('compare'), true)}${symbols}${pin}
    <g class="pointer"></g></svg>`;
  const cursor = box.querySelector('.pointer');
  let pos = initial;
  box.setAttribute('aria-valuemax', count-1);
  function inspect(i) {
    pos = Math.max(0, Math.min(i, count-1));
    const label = describe(pos);
    box.setAttribute('aria-valuenow', pos);
    box.setAttribute('aria-valuetext', label);
    box.nextElementSibling.textContent = label;
    const xx = x(pos);
    cursor.innerHTML = `<rect x="${xx-Math.max(2,stride*.4)}" y="${top}" width="${Math.max(4,stride*.8)}"
      height="${floor-top}" fill="var(--sub)" opacity=".13"/>` +
      [actual[pos],reference[pos]].map((v,index) => v == null ? '' :
        `<circle cx="${xx}" cy="${y(v)}" r="3" fill="${index ? 'var(--compare)' : 'var(--primary)'}" stroke="var(--surface)"/>`).join('');
  }
  const at = e => Math.round((e.clientX - box.getBoundingClientRect().left - x(0))/stride);
  box.onpointermove = e => { if (e.pointerType === 'mouse') inspect(at(e)); };
  box.onpointerleave = () => { if (!bars && document.activeElement !== box) inspect(initial); };
  box.onblur = () => inspect(initial);
  box.onclick = e => {
    inspect(at(e));
    if (select) select(pos);
  };
  box.onkeydown = e => {
    const step = {Home:0, End:count-1, ArrowRight:pos+1, ArrowLeft:pos-1, ArrowUp:pos+1, ArrowDown:pos-1};
    if (Object.hasOwn(step, e.key)) {
      e.preventDefault();
      inspect(step[e.key]);
    } else if (select && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      select(pos);
    }
  };
  inspect(pos);
}

export function dailyCurve(box, rows, choice, initial, select, comparison) {
  draw(box, rows.map(d => d.actual_kwh), rows.map(d => d[choice]), rows.map(rows.length > 365 ? month : shortDay), initial,
    i => {
      const d = rows[i];
      return `${d.date_utc}　${t('实际','Actual')} ${fmt(d.actual_kwh)}　${comparison} ${fmt(d[choice])} kWh`;
    }, select, rows.map(d => d.status));
}

export function hourlyCurve(box, day, weekAgo) {
  const ref = weekAgo?.hours || Array(24).fill(null);
  const peak = day.hours.indexOf(Math.max(...day.hours));
  draw(box, day.hours, ref, day.hours.map((_, i) => hour(i)), peak,
    i => `${hour(i)}　${t('当日','Actual')} ${fmt(day.hours[i])}　${t('上周','Last week')} ${fmt(ref[i])} kWh` +
      (day.estimated[i] ? `　${day.estimated[i]} ${t('个分钟区间涉及插补','estimated intervals')}` : ''),
    null, day.estimated, day.attribution?.window);
}

// Highlight the largest change, keeping the selected hour or day after a resize.
export function comparisonCurve(box, before, after, days=null) {
  const changes = after.map((value,h)=>Math.abs(value-before[h]));
  const focus = box.hasAttribute('aria-valuenow') ? Number(box.getAttribute('aria-valuenow')) :
    changes.indexOf(Math.max(...changes));
  draw(box, after, before, days ? days.map(shortDay) : after.map((_,h)=>hour(h)), focus,
    h=>days ? `${days[h].date_utc}　${t('基准','Reference')} ${fmt(before[h])}　${t('实测','Observed')} ${fmt(after[h])} kWh` :
      `${hour(h)} UTC　${t('前','Before')} ${fmt(before[h])} → ${t('后','After')} ${fmt(after[h])} kWh`,
    null, []);
}

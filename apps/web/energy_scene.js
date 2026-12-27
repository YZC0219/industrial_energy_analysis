/* Offline isometric 3D energy twin: strict layered depth, back-face culling, and live report data binding. */
(() => {
  'use strict';
  const host = document.querySelector('[data-energy-scene]');
  const canvas = host?.querySelector('canvas');
  const ctx = canvas?.getContext('2d');
  if (!ctx) return;

  const motionBtn = host.querySelector('[data-scene-action="motion"]');
  const resetBtn = host.querySelector('[data-scene-action="reset"]');
  const captionEl = host.querySelector('.scene-caption');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const darkSystem = matchMedia('(prefers-color-scheme: dark)');

  // Create live hover HUD inside scene container
  let hud = host.querySelector('.scene-hud');
  if (!hud) {
    hud = document.createElement('div');
    hud.className = 'scene-hud';
    hud.hidden = true;
    host.appendChild(hud);
  }

  let width = 0, height = 0, scale = 1, centerY = 0;
  let yaw = -0.58, pitch = 0.56, targetYaw = -0.58;
  let phase = 0, running = !reduced.matches;
  let frame = 0, last = 0, visible = true;
  let dragging = false, startX = 0, startYaw = yaw;
  let hoveredKey = null, hitRegions = [];

  const SLOTS = [
    { key: '电力',     match: ['电力', 'electricity', 'grid'],             x: -2.28, z: -1.20, kind: 'elec',  accentDark: '#3dd69b', accentLight: '#1f7a58' },
    { key: '天然气',   match: ['天然气', '燃气', 'natural gas', 'gas'],     x:  0.00, z: -1.20, kind: 'gas',   accentDark: '#f09a4e', accentLight: '#c7611d' },
    { key: '蒸汽',     match: ['蒸汽', '热力', 'steam'],                    x:  2.28, z: -1.20, kind: 'steam', accentDark: '#69b3f5', accentLight: '#286db8' },
    { key: '压缩空气', match: ['压缩空气', '空压', 'compressed air', 'air'], x: -2.28, z:  1.20, kind: 'air',   accentDark: '#7dd3c8', accentLight: '#29827a' },
    { key: '工业水',   match: ['工业水', '自来水', '循环水', 'water'],      x:  0.00, z:  1.20, kind: 'water', accentDark: '#6ca0dc', accentLight: '#366da6' },
    { key: '柴油',     match: ['柴油', '燃油', 'diesel'],                   x:  2.28, z:  1.20, kind: 'oil',   accentDark: '#d8b75c', accentLight: '#9c781d' },
  ];

  function isDark() {
    return document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === 'dark'
      : darkSystem.matches;
  }

  function palette() {
    const dark = isDark();
    return dark ? {
      dark: true,
      plateTop: '#1c3027', plateSide: '#13221c', plateEdge: 'rgba(138,216,181,0.30)',
      grid: 'rgba(138,216,181,0.08)', padFill: 'rgba(255,255,255,0.035)', padInactive: 'rgba(138,216,181,0.16)',
      pipe: 'rgba(141,196,168,0.34)', pipeGlow: '#7ee0b4', hub: '#9de8c2',
      shadow: 'rgba(0,0,0,0.42)', ao: 'rgba(0,0,0,0.36)',
      metal: '#89a399', body: '#36584b', bodyAlt: '#486b5d',
      pillBg: 'rgba(16,28,23,0.90)', pillBorder: 'rgba(141,216,181,0.34)',
      pillText: '#ecf5ef', pillSub: '#9cb5a9', ghostText: 'rgba(165,190,178,0.46)',
      rimStroke: 'rgba(220,248,232,0.16)', hoverStroke: '#b8f0d4',
      steam: 'rgba(205,232,248,0.30)',
    } : {
      dark: false,
      plateTop: '#d7e0d6', plateSide: '#b8c5b8', plateEdge: 'rgba(25,47,40,0.22)',
      grid: 'rgba(25,47,40,0.075)', padFill: 'rgba(25,47,40,0.045)', padInactive: 'rgba(25,47,40,0.18)',
      pipe: 'rgba(36,104,76,0.28)', pipeGlow: '#1f7a58', hub: '#1f7a58',
      shadow: 'rgba(20,42,33,0.13)', ao: 'rgba(20,42,33,0.16)',
      metal: '#b5c4bc', body: '#45755f', bodyAlt: '#5f8b77',
      pillBg: 'rgba(252,253,251,0.93)', pillBorder: 'rgba(25,47,40,0.16)',
      pillText: '#162b23', pillSub: '#51665d', ghostText: 'rgba(72,96,86,0.48)',
      rimStroke: 'rgba(255,255,255,0.34)', hoverStroke: '#1a6648',
      steam: 'rgba(90,130,165,0.20)',
    };
  }

  function readEnergyData() {
    const mix = window.REPORT && Array.isArray(window.REPORT.energy_mix) ? window.REPORT.energy_mix : null;
    const map = new Map();
    if (!mix || !mix.length) {
      // Fallback schematic mode when template opened without injected REPORT payload
      SLOTS.forEach((s, i) => map.set(s.key, {
        active: true, tce: 100 - i * 10, cost: 0, pct: +(100 / 6).toFixed(1), scaleH: 1.0,
      }));
      return { map, hasData: false, activeCount: SLOTS.length };
    }
    const totalTce = mix.reduce((acc, r) => acc + (Number(r.tce) || 0), 0);
    const maxPct = Math.max(...mix.map(r => {
      const t = Number(r.tce) || 0;
      return r.tce_pct !== undefined ? Number(r.tce_pct) : (totalTce > 0 ? t / totalTce * 100 : 0);
    }), 1);

    SLOTS.forEach(slot => {
      const hit = mix.find(r => {
        const nm = String(r.name || r.energy || '').toLowerCase();
        return slot.match.some(m => nm === m || nm.includes(m));
      });
      const tce = hit ? (Number(hit.tce) || 0) : 0;
      const cost = hit ? (Number(hit.cost) || 0) : 0;
      const pct = hit
        ? (hit.tce_pct !== undefined ? Number(hit.tce_pct) : (totalTce > 0 ? tce / totalTce * 100 : 0))
        : 0;
      const active = Boolean(hit && (tce > 0 || cost > 0));
      const rel = active ? Math.sqrt(Math.max(pct, 0) / maxPct) : 0;
      map.set(slot.key, {
        active,
        tce,
        cost,
        pct: +pct.toFixed(1),
        scaleH: active ? (0.76 + 0.34 * rel) : 0.4,
      });
    });
    const activeCount = [...map.values()].filter(v => v.active).length;
    return { map, hasData: true, activeCount };
  }

  // Right-handed 3D projection: +X right, +Y up, +Z toward front camera when yaw=0
  function project(pt) {
    const [x, y, z] = pt;
    const cy = Math.cos(yaw), sy = Math.sin(yaw);
    const cp = Math.cos(pitch), sp = Math.sin(pitch);
    const rx = x * cy - z * sy;
    const rz = x * sy + z * cy;
    return {
      x: width / 2 + rx * scale,
      y: centerY + (rz * sp - y * cp) * scale,
      d: rz * cp + y * sp,
    };
  }

  function hexToRgb(hex) {
    const n = parseInt(hex.slice(1), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  function litColor(hex, factor, lift = 0) {
    const [r, g, b] = hexToRgb(hex);
    const c = v => Math.max(0, Math.min(255, Math.round(v * factor + lift)));
    return `rgb(${c(r)},${c(g)},${c(b)})`;
  }

  function rgbaHex(hex, alpha) {
    const [r, g, b] = hexToRgb(hex);
    return `rgba(${r},${g},${b},${alpha})`;
  }

  // Studio key-light direction in world space (upper-left-front)
  const LIGHT = [-0.46, 0.80, 0.38];

  function faceNormal(pts) {
    const [a, b, c] = pts;
    const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2];
    const vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
    const nx = uy * vz - uz * vy;
    const ny = uz * vx - ux * vz;
    const nz = ux * vy - uy * vx;
    const len = Math.hypot(nx, ny, nz) || 1;
    return [nx / len, ny / len, nz / len];
  }

  // Push outward-CCW face with true back-face culling (2D screen cross < 0 is visible)
  function pushFace(out, pts, baseHex, stroke, extraBoost = 0) {
    const proj = pts.map(project);
    const e1x = proj[1].x - proj[0].x, e1y = proj[1].y - proj[0].y;
    const e2x = proj[2].x - proj[0].x, e2y = proj[2].y - proj[0].y;
    if (e1x * e2y - e1y * e2x >= -0.05) return; // Back-face culled!

    const [nx, ny, nz] = faceNormal(pts);
    const ndl = Math.max(0, nx * LIGHT[0] + ny * LIGHT[1] + nz * LIGHT[2]);
    const sky = ny > 0.2 ? 0.14 * ny : 0;
    const factor = 0.58 + 0.44 * ndl + sky + extraBoost;
    const lift = ny > 0.5 ? 10 : 0;
    const depth = proj.reduce((s, q) => s + q.d, 0) / proj.length;
    out.push({ proj, fill: litColor(baseHex, factor, lift), stroke, depth });
  }

  // Box with exact outward CCW faces
  function addBox(out, x, z, w, d, h, hex, y = 0, stroke = null, boost = 0) {
    const x0 = x - w / 2, x1 = x + w / 2;
    const z0 = z - d / 2, z1 = z + d / 2;
    const y0 = y, y1 = y + h;
    // Top (+Y): CCW viewed from +Y
    pushFace(out, [[x0,y1,z0],[x0,y1,z1],[x1,y1,z1],[x1,y1,z0]], hex, stroke, boost + 0.04);
    // Front (+Z)
    pushFace(out, [[x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1]], hex, stroke, boost);
    // Back (-Z)
    pushFace(out, [[x1,y0,z0],[x0,y0,z0],[x0,y1,z0],[x1,y1,z0]], hex, stroke, boost);
    // Right (+X)
    pushFace(out, [[x1,y0,z1],[x1,y0,z0],[x1,y1,z0],[x1,y1,z1]], hex, stroke, boost);
    // Left (-X)
    pushFace(out, [[x0,y0,z0],[x0,y0,z1],[x0,y1,z1],[x0,y1,z0]], hex, stroke, boost);
  }

  // Cylinder with outward CCW side quads + top cap
  function addCyl(out, x, z, r, h, hex, y = 0, segs = 20, stroke = null, boost = 0) {
    const top = [];
    for (let i = 0; i < segs; i++) {
      // Traverse CW in (x,z) so +Y top face is CCW when viewed from above, and side quads are CCW from outside
      const a0 = (i / segs) * Math.PI * 2;
      const a1 = ((i + 1) / segs) * Math.PI * 2;
      const p0 = [x + Math.cos(a0) * r, y, z + Math.sin(a0) * r];
      const p1 = [x + Math.cos(a1) * r, y, z + Math.sin(a1) * r];
      const q0 = [p0[0], y + h, p0[2]];
      const q1 = [p1[0], y + h, p1[2]];
      // Viewed from outside (radial normal = (cos, 0, sin)): CCW is p1 -> p0 -> q0 -> q1
      pushFace(out, [p1, p0, q0, q1], hex, null, boost);
      top.push(q0);
    }
    // Top cap CCW from +Y
    pushFace(out, top.slice().reverse(), hex, stroke, boost + 0.06);
  }

  function drawPoly(proj, fill, stroke, lw = 0.7) {
    ctx.beginPath();
    for (let i = 0; i < proj.length; i++) {
      i ? ctx.lineTo(proj[i].x, proj[i].y) : ctx.moveTo(proj[i].x, proj[i].y);
    }
    ctx.closePath();
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke(); }
  }

  function drawPoly3D(pts, fill, stroke, lw = 0.8, dash = null) {
    ctx.save();
    if (dash) ctx.setLineDash(dash);
    drawPoly(pts.map(project), fill, stroke, lw);
    ctx.restore();
  }

  function drawPath3D(pts, stroke, lw = 1.6) {
    ctx.beginPath();
    pts.forEach((p, i) => {
      const q = project(p);
      i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y);
    });
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lw;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.stroke();
  }

  function drawEnergyPulse(a, b, t, color) {
    const p = [
      a[0] + (b[0] - a[0]) * t,
      a[1] + (b[1] - a[1]) * t,
      a[2] + (b[2] - a[2]) * t,
    ];
    const tTail = Math.max(0, t - 0.18);
    const pTail = [
      a[0] + (b[0] - a[0]) * tTail,
      a[1] + (b[1] - a[1]) * tTail,
      a[2] + (b[2] - a[2]) * tTail,
    ];
    const q = project(p), qt = project(pTail);
    const grad = ctx.createLinearGradient(qt.x, qt.y, q.x, q.y);
    grad.addColorStop(0, rgbaHex(color, 0));
    grad.addColorStop(1, rgbaHex(color, 0.95));
    ctx.beginPath();
    ctx.moveTo(qt.x, qt.y);
    ctx.lineTo(q.x, q.y);
    ctx.strokeStyle = grad;
    ctx.lineWidth = 2.6;
    ctx.lineCap = 'round';
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(q.x, q.y, 2.5, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
  }

  function buildEquipmentFaces(slot, info, p, isHovered) {
    const faces = [];
    const accent = p.dark ? slot.accentDark : slot.accentLight;
    const stroke = isHovered ? p.hoverStroke : p.rimStroke;
    const boost = isHovered ? 0.14 : 0;
    const s = info.scaleH;
    const { x, z, kind } = slot;

    if (kind === 'elec') {
      // Substation transformer bank + cooling fins + high-voltage roof bushings
      addBox(faces, x, z, 1.24, 0.84, 0.62 * s, p.body, 0, stroke, boost);
      for (let i = 0; i < 4; i++) {
        addBox(faces, x - 0.42 + i * 0.28, z, 0.11, 0.94, 0.72 * s, p.metal, 0.08, null, boost);
      }
      addBox(faces, x - 0.56, z + 0.04, 0.30, 0.54, 1.08 * s, accent, 0, stroke, boost);
      // Roof insulator pillars
      addCyl(faces, x + 0.24, z - 0.18, 0.06, 0.32, accent, 0.62 * s, 10, null, boost + 0.08);
      addCyl(faces, x + 0.44, z + 0.12, 0.06, 0.32, accent, 0.62 * s, 10, null, boost + 0.08);
    } else if (kind === 'gas') {
      // High-pressure twin storage vessels + regulator skid
      addCyl(faces, x - 0.10, z, 0.42, 1.55 * s, p.metal, 0, 20, stroke, boost);
      addCyl(faces, x - 0.10, z, 0.445, 0.12, accent, 1.10 * s, 20, null, boost + 0.06);
      addCyl(faces, x + 0.54, z + 0.06, 0.30, 1.12 * s, accent, 0, 18, stroke, boost);
      addBox(faces, x - 0.68, z + 0.04, 0.38, 0.52, 0.44 * s, p.body, 0, stroke, boost);
    } else if (kind === 'steam') {
      // Industrial boiler hall + twin tall insulated stacks
      addBox(faces, x, z, 1.16, 0.86, 0.78 * s, p.body, 0, stroke, boost);
      addBox(faces, x, z, 0.96, 0.66, 0.14, p.metal, 0.78 * s, null, boost);
      addCyl(faces, x - 0.26, z - 0.08, 0.13, 1.48 * s, p.metal, 0.62 * s, 16, stroke, boost);
      addCyl(faces, x - 0.26, z - 0.08, 0.15, 0.12, accent, 1.85 * s, 16, null, boost + 0.08);
      addCyl(faces, x + 0.28, z - 0.08, 0.12, 1.18 * s, p.metal, 0.62 * s, 16, stroke, boost);
      addCyl(faces, x + 0.28, z - 0.08, 0.14, 0.10, accent, 1.56 * s, 16, null, boost + 0.08);
    } else if (kind === 'air') {
      // Compressor housing + twin vertical air receiver tanks
      addBox(faces, x - 0.16, z, 1.02, 0.74, 0.56 * s, p.bodyAlt, 0, stroke, boost);
      addBox(faces, x - 0.16, z, 0.76, 0.52, 0.20, accent, 0.56 * s, stroke, boost);
      addCyl(faces, x + 0.52, z - 0.14, 0.18, 0.96 * s, p.metal, 0, 16, stroke, boost);
      addCyl(faces, x + 0.52, z + 0.22, 0.15, 0.78 * s, accent, 0, 16, stroke, boost);
    } else if (kind === 'water') {
      // Twin cylindrical cooling/process tanks with water-level rim
      addCyl(faces, x - 0.18, z, 0.45, 0.74 * s, accent, 0, 22, stroke, boost);
      addCyl(faces, x - 0.18, z, 0.36, 0.06, p.metal, 0.74 * s, 20, null, boost + 0.08);
      addCyl(faces, x + 0.54, z + 0.08, 0.29, 0.56 * s, p.metal, 0, 18, stroke, boost);
      addBox(faces, x + 0.54, z - 0.34, 0.34, 0.26, 0.30, p.body, 0, stroke, boost);
    } else if (kind === 'oil') {
      // Fuel storage tank + bund curb + metering cabinet
      addBox(faces, x - 0.10, z, 1.02, 0.92, 0.12, p.body, 0, stroke, boost);
      addCyl(faces, x - 0.10, z, 0.40, 0.84 * s, accent, 0.10, 20, stroke, boost);
      addBox(faces, x + 0.58, z + 0.06, 0.34, 0.48, 0.62 * s, p.metal, 0, stroke, boost);
    }

    // Sort faces strictly back-to-front within this module
    faces.sort((a, b) => a.depth - b.depth);
    return faces;
  }

  function roundedRect(x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function updateCaption(data) {
    if (!captionEl) return;
    if (!data.hasData) {
      captionEl.textContent = '六类能源 · 三维空间示意（拖拽旋转 · 悬停查数）';
      return;
    }
    const actives = SLOTS
      .map(s => ({ key: s.key, ...data.map.get(s.key) }))
      .filter(v => v.active)
      .sort((a, b) => b.pct - a.pct);
    if (actives.length === SLOTS.length) {
      captionEl.textContent = `全厂六类能源占比示意（主导：${actives[0].key} ${actives[0].pct}% · 拖拽旋转 / 悬停查数）`;
    } else if (actives.length > 0) {
      const names = actives.map(a => `${a.key} ${a.pct}%`).join('、');
      const rest = SLOTS.length - actives.length;
      const label = window.REPORT?.source_info?.data_kind === 'research_input' ? '研究输入' : '记录用能';
      captionEl.textContent = `${label}：${names}（其余 ${rest} 类无数据 · 拖拽旋转 / 悬停查数）`;
    }
  }

  function updateHud(data, p) {
    if (!hoveredKey) {
      hud.hidden = true;
      return;
    }
    const slot = SLOTS.find(s => s.key === hoveredKey);
    const info = slot ? data.map.get(slot.key) : null;
    if (!slot || !info) { hud.hidden = true; return; }
    const accent = p.dark ? slot.accentDark : slot.accentLight;
    hud.hidden = false;
    if (!info.active) {
      hud.innerHTML = `<i style="background:${p.pillSub}"></i><b>${slot.key}</b><span>当前数据集未提供此类能源</span>`;
      return;
    }
    const tceStr = info.tce >= 1000
      ? info.tce.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
      : info.tce.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
    const costStr = info.cost > 0
      ? ` · 费用 ¥${info.cost >= 10000 ? (info.cost / 10000).toFixed(1) + '万' : Math.round(info.cost).toLocaleString('zh-CN')}`
      : '';
    hud.innerHTML = `<i style="background:${accent}"></i><b>${slot.key}</b><span>${data.hasData ? `${tceStr} tce · 占比 ${info.pct}%${costStr}` : '能源子系统示意'}</span>`;
  }

  function render() {
    if (!width || !height) return;
    const p = palette();
    const data = readEnergyData();
    updateCaption(data);
    updateHud(data, p);

    ctx.clearRect(0, 0, width, height);
    hitRegions = [];

    // ---- LAYER 0: Soft Drop Shadow under Platform ----
    drawPoly3D(
      [[-3.95, -0.34, -2.55], [4.15, -0.34, -2.55], [4.15, -0.34, 2.65], [-3.95, -0.34, 2.65]],
      p.shadow, null
    );

    // ---- LAYER 1: Beveled Base Platform Deck (ALWAYS drawn BEFORE buildings!) ----
    const plateFaces = [];
    addBox(plateFaces, 0, 0, 7.6, 4.9, 0.24, p.plateTop, -0.24, p.plateEdge, 0);
    plateFaces.sort((a, b) => a.depth - b.depth);
    plateFaces.forEach(f => drawPoly(f.proj, f.fill, f.stroke, 0.9));

    // Architectural Blueprint Grid on Deck (y = 0.002)
    for (let gx = -3.0; gx <= 3.01; gx += 0.75) {
      drawPath3D([[gx, 0.002, -2.35], [gx, 0.002, 2.35]], p.grid, 0.75);
    }
    for (let gz = -2.0; gz <= 2.01; gz += 0.8) {
      drawPath3D([[-3.65, 0.002, gz], [3.65, 0.002, gz]], p.grid, 0.75);
    }

    // Mounting Zone Pads (y = 0.004)
    SLOTS.forEach(slot => {
      const info = data.map.get(slot.key);
      const accent = p.dark ? slot.accentDark : slot.accentLight;
      const isHov = hoveredKey === slot.key;
      const padPts = [
        [slot.x - 0.88, 0.004, slot.z - 0.64],
        [slot.x + 0.88, 0.004, slot.z - 0.64],
        [slot.x + 0.88, 0.004, slot.z + 0.64],
        [slot.x - 0.88, 0.004, slot.z + 0.64],
      ];
      if (info.active) {
        drawPoly3D(padPts, isHov ? rgbaHex(accent, p.dark ? 0.22 : 0.16) : rgbaHex(accent, p.dark ? 0.09 : 0.07),
          isHov ? accent : rgbaHex(accent, 0.36), isHov ? 1.3 : 0.85);
      } else {
        drawPoly3D(padPts, p.padFill, isHov ? p.pillSub : p.padInactive, 0.85, [4, 3]);
      }
    });

    // ---- LAYER 2: Recessed Energy Bus & Animated Glowing Flow Pulses (y = 0.01) ----
    drawPath3D([[-3.15, 0.01, 0], [3.15, 0.01, 0]], p.pipe, 1.8);
    SLOTS.forEach((slot, idx) => {
      const info = data.map.get(slot.key);
      const accent = p.dark ? slot.accentDark : slot.accentLight;
      const zStart = slot.z < 0 ? slot.z + 0.64 : slot.z - 0.64;
      drawPath3D([[slot.x, 0.01, zStart], [slot.x, 0.01, 0]], info.active ? rgbaHex(accent, 0.58) : p.pipe, info.active ? 1.8 : 1.0);
      if (info.active) {
        const speed = 0.00045 + (info.pct / 100) * 0.00035;
        const t1 = ((phase * speed + idx * 0.23) % 1 + 1) % 1;
        drawEnergyPulse([slot.x, 0.016, zStart], [slot.x, 0.016, 0], t1, accent);
        if (Math.abs(slot.x) > 0.1) {
          const t2 = ((phase * speed + idx * 0.23 + 0.5) % 1 + 1) % 1;
          drawEnergyPulse([slot.x, 0.016, 0], [0, 0.016, 0], t2, accent);
        }
      }
    });
    // Central metering bus node
    const hubPt = project([0, 0.02, 0]);
    ctx.beginPath();
    ctx.arc(hubPt.x, hubPt.y, 4.2, 0, Math.PI * 2);
    ctx.fillStyle = rgbaHex(p.hub, 0.26);
    ctx.fill();
    ctx.beginPath();
    ctx.arc(hubPt.x, hubPt.y, 2.3, 0, Math.PI * 2);
    ctx.fillStyle = p.hub;
    ctx.fill();

    // ---- LAYER 3: Contact AO Shadows under Active Equipment ----
    SLOTS.forEach(slot => {
      const info = data.map.get(slot.key);
      if (!info.active) return;
      drawPoly3D([
        [slot.x - 0.72, 0.012, slot.z - 0.48],
        [slot.x + 0.76, 0.012, slot.z - 0.48],
        [slot.x + 0.76, 0.012, slot.z + 0.52],
        [slot.x - 0.72, 0.012, slot.z + 0.52],
      ], p.ao, null);
    });

    // ---- LAYER 4: Equipment Modules Sorted Strictly Back-to-Front ----
    const sortedSlots = SLOTS.map(slot => {
      const d = project([slot.x, 0, slot.z]).d;
      return { slot, d };
    }).sort((a, b) => a.d - b.d);

    const pendingLabels = [];

    sortedSlots.forEach(({ slot }) => {
      const info = data.map.get(slot.key);
      const isHov = hoveredKey === slot.key;
      const accent = p.dark ? slot.accentDark : slot.accentLight;

      if (!info.active) {
        // Record clickable/hoverable footprint for ghost slot
        const cPt = project([slot.x, 0.02, slot.z]);
        hitRegions.push({ key: slot.key, x0: cPt.x - 28, y0: cPt.y - 16, x1: cPt.x + 28, y1: cPt.y + 16 });
        ctx.font = '10px "Microsoft YaHei","PingFang SC",sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillStyle = p.ghostText;
        ctx.fillText(slot.key, cPt.x, cPt.y);
        return;
      }

      const faces = buildEquipmentFaces(slot, info, p, isHov);
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      faces.forEach(f => {
        drawPoly(f.proj, f.fill, f.stroke, isHov ? 1.05 : 0.65);
        f.proj.forEach(q => {
          if (q.x < minX) minX = q.x;
          if (q.x > maxX) maxX = q.x;
          if (q.y < minY) minY = q.y;
          if (q.y > maxY) maxY = q.y;
        });
      });

      // Gentle steam wisps above active steam stacks
      if (slot.kind === 'steam' && !reduced.matches) {
        for (let k = 0; k < 3; k++) {
          const prog = ((phase * 0.00045 + k * 0.33) % 1 + 1) % 1;
          const puff = project([slot.x - 0.26 + Math.sin(prog * 4 + k) * 0.08, 2.15 * info.scaleH + prog * 0.65, slot.z - 0.08]);
          ctx.beginPath();
          ctx.arc(puff.x, puff.y, 2.5 + prog * 4.5, 0, Math.PI * 2);
          ctx.fillStyle = p.steam;
          ctx.globalAlpha = 1 - prog;
          ctx.fill();
          ctx.globalAlpha = 1;
        }
      }

      hitRegions.push({ key: slot.key, x0: minX - 8, y0: minY - 22, x1: maxX + 8, y1: maxY + 6 });
      const anchorX = (minX + maxX) / 2;
      pendingLabels.push({
        key: slot.key,
        text: data.hasData ? `${slot.key} ${info.pct}%` : slot.key,
        accent,
        anchorX,
        anchorY: minY,
        lx: anchorX,
        ly: Math.max(42, minY - 18),
        isHov,
      });
    });

    // ---- LAYER 5: Collision-Free Screen-Space Pill Callouts ----
    ctx.font = '600 10.5px "Microsoft YaHei","PingFang SC",sans-serif';
    pendingLabels.forEach(lb => {
      lb.w = Math.ceil(ctx.measureText(lb.text).width) + 22;
      lb.h = 20;
      lb.lx = Math.max(lb.w / 2 + 8, Math.min(width - lb.w / 2 - 8, lb.lx));
    });
    // Light vertical separation pass so two pills never overlap
    pendingLabels.sort((a, b) => a.ly - b.ly);
    for (let i = 1; i < pendingLabels.length; i++) {
      for (let j = 0; j < i; j++) {
        const a = pendingLabels[j], b = pendingLabels[i];
        const overlapX = Math.abs(a.lx - b.lx) < (a.w + b.w) / 2 + 4;
        const overlapY = Math.abs(a.ly - b.ly) < a.h + 3;
        if (overlapX && overlapY) {
          b.ly = Math.min(height - 32, a.ly + a.h + 4);
        }
      }
    }

    pendingLabels.forEach(lb => {
      // Subtle vertical leader pin from pill bottom to equipment top
      if (lb.anchorY - (lb.ly + lb.h / 2) > 2) {
        ctx.beginPath();
        ctx.moveTo(lb.anchorX, lb.anchorY - 1);
        ctx.lineTo(lb.lx, lb.ly + lb.h / 2);
        ctx.strokeStyle = rgbaHex(lb.accent, lb.isHov ? 0.9 : 0.52);
        ctx.lineWidth = lb.isHov ? 1.4 : 1.0;
        ctx.stroke();
      }
      // Frosted rounded pill
      roundedRect(lb.lx - lb.w / 2, lb.ly - lb.h / 2, lb.w, lb.h, 6);
      ctx.fillStyle = p.pillBg;
      ctx.fill();
      ctx.strokeStyle = lb.isHov ? lb.accent : p.pillBorder;
      ctx.lineWidth = lb.isHov ? 1.3 : 0.9;
      ctx.stroke();

      // Colored indicator dot
      ctx.beginPath();
      ctx.arc(lb.lx - lb.w / 2 + 8.5, lb.ly, 3, 0, Math.PI * 2);
      ctx.fillStyle = lb.accent;
      ctx.fill();

      // Label text
      ctx.fillStyle = p.pillText;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(lb.text, lb.lx - lb.w / 2 + 15, lb.ly + 0.5);
    });

    canvas.dataset.rendered = 'true';
  }

  function measure() {
    const bounds = canvas.getBoundingClientRect();
    if (bounds.width < 1 || bounds.height < 1) return;
    width = bounds.width;
    height = bounds.height;
    const ratio = Math.min(devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    scale = Math.min(width / 10.4, height / 6.7);
    centerY = height * 0.59;
    render();
  }

  function sync() {
    const active = running && !reduced.matches;
    if (motionBtn) {
      motionBtn.setAttribute('aria-pressed', String(active));
      motionBtn.textContent = active ? '暂停动效' : '开启动效';
    }
    if (frame) cancelAnimationFrame(frame);
    frame = 0; last = 0;
    if (active && visible && !document.hidden) frame = requestAnimationFrame(animate);
    render();
  }

  function animate(time) {
    if (!running || reduced.matches || !visible || document.hidden) { frame = 0; return; }
    const dt = last ? Math.min(time - last, 60) : 0;
    last = time;
    phase += dt;
    if (!dragging) {
      targetYaw = -0.58 + Math.sin(phase * 0.00022) * 0.22;
      yaw += (targetYaw - yaw) * 0.08;
    }
    render();
    frame = requestAnimationFrame(animate);
  }

  motionBtn?.addEventListener('click', () => { running = !running; sync(); });
  resetBtn?.addEventListener('click', () => { yaw = targetYaw = -0.58; pitch = 0.56; phase = 0; render(); });

  canvas.addEventListener('pointerdown', event => {
    if (event.pointerType === 'touch') return;
    running = false; sync();
    dragging = true; startX = event.clientX; startYaw = yaw;
    canvas.setPointerCapture(event.pointerId);
  });

  canvas.addEventListener('pointermove', event => {
    const rect = canvas.getBoundingClientRect();
    const mx = event.clientX - rect.left;
    const my = event.clientY - rect.top;
    if (dragging) {
      yaw = startYaw + (event.clientX - startX) * 0.0075;
      render();
      return;
    }
    // Hit-test modules from front to back
    let hit = null;
    for (let i = hitRegions.length - 1; i >= 0; i--) {
      const r = hitRegions[i];
      if (mx >= r.x0 && mx <= r.x1 && my >= r.y0 && my <= r.y1) { hit = r.key; break; }
    }
    if (hit !== hoveredKey) {
      hoveredKey = hit;
      canvas.style.cursor = hit ? 'pointer' : 'grab';
      render();
    }
  });

  canvas.addEventListener('pointerleave', () => {
    if (hoveredKey) { hoveredKey = null; render(); }
  });

  const stopDrag = () => { dragging = false; };
  canvas.addEventListener('pointerup', stopDrag);
  canvas.addEventListener('pointercancel', stopDrag);

  new ResizeObserver(measure).observe(canvas);
  new MutationObserver(() => { measure(); sync(); }).observe(
    document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'data-report-panel', 'class'] }
  );
  new IntersectionObserver(entries => { visible = entries[0].isIntersecting; sync(); }, { threshold: 0.05 }).observe(host);
  document.addEventListener('visibilitychange', sync);
  reduced.addEventListener('change', () => { if (reduced.matches) running = false; sync(); });
  darkSystem.addEventListener('change', render);
  measure();
  sync();
})();

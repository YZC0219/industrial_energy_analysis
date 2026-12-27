const $ = id => document.getElementById(id);

const REAL_PLANTS = {
  OPSD_DE:         { badge: '真实实测 · 德国 OPSD 3 厂',  title: '德国 OPSD 3 厂' },
  REAL_FACTORY_25: { badge: '真实实测 · 英国离散制造厂', title: '英国离散制造厂' },
  REAL_STEEL_KR:   { badge: '真实实测 · 韩国光阳钢厂',   title: '韩国光阳钢厂' },
  REAL_HYBRID_24:  { badge: '真实实测 · 欧洲电热蒸汽厂', title: '欧洲电热蒸汽厂' },
};

const qp = new URLSearchParams(location.search);
let currentTheme = localStorage.getItem('energy-theme') || (matchMedia('(prefers-color-scheme:dark)').matches ? 'dark' : 'light');
let currentMode = qp.get('mode') === 'sim' ? 'sim' : 'real';
let currentRealPlant = REAL_PLANTS[qp.get('plant')] ? qp.get('plant') : 'OPSD_DE';
let currentForecast = qp.get('forecast') === 'auto' ? 'auto' : 'baseline';
let currentPillar = qp.get('pillar') || qp.get('sim') || (qp.get('site') ? 'replay' : 'diagnostics');
if (!['diagnostics', 'report', 'dash', 'replay'].includes(currentPillar)) currentPillar = 'diagnostics';
if (currentMode === 'sim' && currentPillar === 'replay') currentPillar = 'diagnostics';

let opsdLoaded = false;
let loadedKind = ''; // 'diagnostics' | 'report:<plantId>:<forecast>'
let loadedPlant = '';
let loadedForecast = '';

function activePlantId() {
  return currentMode === 'sim' ? 'P01' : currentRealPlant;
}

function iframeUrl(pillar, plantId, themeVal) {
  const fParam = plantId === 'OPSD_DE' ? `&forecast=${encodeURIComponent(currentForecast)}` : '';
  if (pillar === 'diagnostics') {
    return `/diagnostics?embed=1&host=opsd&plant_id=${encodeURIComponent(plantId)}${fParam}&theme=${themeVal}`;
  }
  const base = plantId === 'P01' ? '/report' : `/real-report/${encodeURIComponent(plantId)}`;
  return pillar === 'dash'
    ? `${base}?view=dash&embed=1${fParam}&theme=${themeVal}`
    : `${base}?embed=1${fParam}&theme=${themeVal}`;
}

function rawUrl(pillar, plantId) {
  const fParam = plantId === 'OPSD_DE' ? `&forecast=${encodeURIComponent(currentForecast)}` : '';
  if (pillar === 'replay') return './?mode=real&pillar=replay';
  if (pillar === 'diagnostics') return `/diagnostics?plant_id=${encodeURIComponent(plantId)}${fParam}`;
  const base = plantId === 'P01' ? '/report' : `/real-report/${encodeURIComponent(plantId)}`;
  if (pillar === 'dash') return `${base}?view=dash${fParam}`;
  return plantId === 'OPSD_DE' ? `${base}?forecast=${encodeURIComponent(currentForecast)}` : base;
}

function syncIframeTheme(value) {
  const frame = $('workFrame');
  if (!frame) return;
  try {
    const doc = frame.contentDocument;
    if (doc && doc.documentElement) {
      doc.documentElement.dataset.theme = value;
      doc.documentElement.setAttribute('data-theme', value);
    }
  } catch (_) {}
}

function applyTheme(value) {
  currentTheme = value;
  document.documentElement.dataset.theme = value;
  $('theme').setAttribute('aria-pressed', String(value === 'dark'));
  syncIframeTheme(value);
}

applyTheme(currentTheme);
$('theme').onclick = () => {
  const next = currentTheme === 'dark' ? 'light' : 'dark';
  localStorage.setItem('energy-theme', next);
  applyTheme(next);
};
$('workFrame')?.addEventListener('load', () => syncIframeTheme(currentTheme));

let opsdLoading = null;

async function ensureOpsdLoaded() {
  if (opsdLoaded) return;
  if (opsdLoading) return opsdLoading;
  opsdLoading = (async () => {
    try {
      const { setupLanguage } = await import('./locale.js');
      setupLanguage(true);
      await import('./electricity.js');
      opsdLoaded = true;
    } catch (err) {
      opsdLoaded = false;
      const elec = $('electricity');
      if (elec) {
        elec.innerHTML =
          '<div class="replay-loading" style="flex-direction:column;gap:12px">' +
          '<div>电表回放模块加载失败，请确认本地服务正常运行后重试。</div>' +
          '<button type="button" id="retryReplayBtn" style="padding:7px 14px;border-radius:8px;border:1px solid var(--line);background:var(--surface);color:var(--ink);cursor:pointer;font-size:12px">重新加载</button>' +
          '</div>';
        const btn = $('retryReplayBtn');
        if (btn) {
          btn.onclick = () => {
            elec.innerHTML = '<div class="replay-loading"><span class="spinner"></span><span>加载公开数据中 · Loading public data...</span></div>';
            ensureOpsdLoaded();
          };
        }
      }
      throw err;
    } finally {
      opsdLoading = null;
    }
  })();
  return opsdLoading;
}

function fadeIn(el) {
  el.classList.remove('panel-fade');
  void el.offsetWidth;
  el.classList.add('panel-fade');
}

function updateUrl() {
  const u = new URL(location.href);
  if (currentPillar !== 'replay') {
    u.searchParams.set('mode', currentMode);
  }
  u.searchParams.set('pillar', currentPillar);
  u.searchParams.delete('sim');
  if (currentMode === 'real') {
    u.searchParams.set('plant', currentRealPlant);
    if (currentRealPlant === 'OPSD_DE') u.searchParams.set('forecast', currentForecast);
    else u.searchParams.delete('forecast');
  } else {
    u.searchParams.delete('plant');
    u.searchParams.delete('forecast');
  }
  history.replaceState(null, '', u);
}

async function renderView(pushUrl = true) {
  const isSim = currentMode === 'sim';
  if (isSim && currentPillar === 'replay') currentPillar = 'diagnostics';
  const pid = activePlantId();

  // Header mode pills & badge
  const plantBtn = $('plantLink'), publicBtn = $('publicLink');
  plantBtn.classList.toggle('is-active', isSim);
  publicBtn.classList.toggle('is-active', !isSim);
  if (isSim) {
    plantBtn.setAttribute('aria-current', 'page');
    publicBtn.removeAttribute('aria-current');
  } else {
    publicBtn.setAttribute('aria-current', 'page');
    plantBtn.removeAttribute('aria-current');
  }
  $('realPlantWrap').hidden = isSim || currentPillar === 'replay';
  if ($('forecastWrap')) {
    $('forecastWrap').hidden = isSim || currentPillar === 'replay' || currentRealPlant !== 'OPSD_DE';
    if ($('forecastSelect')) $('forecastSelect').value = currentForecast;
  }
  $('simMeta').hidden = !isSim;
  $('replayTab').hidden = isSim;
  $('realPlantSelect').value = currentRealPlant;

  document.querySelectorAll('[data-pillar]').forEach(btn => {
    btn.setAttribute('aria-pressed', String(btn.dataset.pillar === currentPillar));
  });

  const openRaw = $('openRaw');
  if (openRaw) openRaw.href = rawUrl(currentPillar, pid);

  const badge = $('source');
  const langBtn = $('language');
  const workShell = $('workShell');
  const elec = $('electricity');

  if (currentPillar === 'replay') {
    workShell.hidden = true;
    elec.hidden = false;
    fadeIn(elec);
    if (langBtn) langBtn.hidden = false;
    if (badge) badge.textContent = new URLSearchParams(location.search).get('lang') === 'en' ? 'OPSD archive' : 'OPSD 24h 电表回放';
    document.title = '真实工厂 · 24h 电表回放 | EnergyTrace';
    try {
      await ensureOpsdLoaded();
      window.dispatchEvent(new Event('resize'));
    } catch (_) {}
  } else {
    elec.hidden = true;
    workShell.hidden = false;
    if (langBtn) langBtn.hidden = true;
    const pLabel = isSim ? 'P01 模拟基准厂' : REAL_PLANTS[currentRealPlant].title;
    if (badge) badge.textContent = isSim ? '模拟基准 · P01' : REAL_PLANTS[currentRealPlant].badge;
    const pillarTitle = { diagnostics: '智能诊断操作台', report: '全厂体检报告', dash: '数据大屏' }[currentPillar];
    document.title = `${pLabel} · ${pillarTitle} | EnergyTrace`;

    const frame = $('workFrame');
    if (currentPillar === 'diagnostics') {
      if (loadedKind === 'diagnostics' && frame.getAttribute('src')) {
        if (loadedPlant !== pid || loadedForecast !== currentForecast) {
          loadedPlant = pid;
          loadedForecast = currentForecast;
          try {
            frame.contentWindow?.postMessage({ type: 'set-plant', plantId: pid, forecast: currentForecast }, location.origin);
          } catch (_) {
            frame.src = iframeUrl('diagnostics', pid, currentTheme);
          }
        }
        syncIframeTheme(currentTheme);
      } else {
        loadedKind = 'diagnostics';
        loadedPlant = pid;
        loadedForecast = currentForecast;
        frame.src = iframeUrl('diagnostics', pid, currentTheme);
      }
    } else {
      // report or dash
      const targetKind = `report:${pid}:${pid === 'OPSD_DE' ? currentForecast : 'baseline'}`;
      if (loadedKind === targetKind && frame.getAttribute('src')) {
        // 0ms instant toggle between report <-> dash inside already-loaded iframe!
        let toggled = false;
        try {
          const btn = frame.contentDocument?.querySelector(`#filterbar button[data-view="${currentPillar}"]`);
          if (btn) {
            btn.click();
            toggled = true;
            syncIframeTheme(currentTheme);
          }
        } catch (_) {}
        if (!toggled) {
          frame.src = iframeUrl(currentPillar, pid, currentTheme);
        }
      } else {
        loadedKind = targetKind;
        loadedPlant = pid;
        loadedForecast = currentForecast;
        frame.src = iframeUrl(currentPillar, pid, currentTheme);
      }
    }
    fadeIn(workShell);
  }

  if (pushUrl) updateUrl();
}

$('plantLink').onclick = () => {
  currentMode = 'sim';
  renderView(true);
};
$('publicLink').onclick = () => {
  currentMode = 'real';
  renderView(true);
};
$('realPlantSelect').onchange = e => {
  const val = e.target.value;
  if (REAL_PLANTS[val]) {
    currentRealPlant = val;
    currentMode = 'real';
    renderView(true);
  }
};
if ($('forecastSelect')) {
  $('forecastSelect').onchange = e => {
    currentForecast = e.target.value === 'auto' ? 'auto' : 'baseline';
    renderView(true);
  };
}
document.querySelectorAll('[data-pillar]').forEach(btn => {
  btn.onclick = () => {
    currentPillar = btn.dataset.pillar;
    renderView(true);
  };
});

// Keep header synced if iframe posts back plant/forecast change
window.addEventListener('message', event => {
  if (event.origin !== location.origin || !event.data) return;
  if (event.data.type === 'diagnostics-plant-changed' && event.data.plantId) {
    const pid = event.data.plantId;
    if (pid === 'P01') {
      currentMode = 'sim';
    } else if (REAL_PLANTS[pid]) {
      currentMode = 'real';
      currentRealPlant = pid;
    }
    if (event.data.forecast === 'auto' || event.data.forecast === 'baseline') {
      currentForecast = event.data.forecast;
    }
    loadedPlant = pid;
    loadedForecast = currentForecast;
    renderView(true);
  }
});

await renderView(false);

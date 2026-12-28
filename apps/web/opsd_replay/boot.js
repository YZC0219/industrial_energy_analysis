const $ = id => document.getElementById(id);

const REAL_PLANTS = {
  OPSD_DE:         { badge: '公开数据 · 德国 OPSD 3 厂',  title: '德国 OPSD 3 厂' },
  REAL_FACTORY_25: { badge: '公开数据 · 爱尔兰制造厂', title: '爱尔兰制造厂' },
  REAL_STEEL_KR:   { badge: '公开数据 · 韩国光阳钢厂',   title: '韩国光阳钢厂' },
  REAL_HYBRID_24:  { badge: '研究输入 · 欧洲蒸汽系统', title: '欧洲蒸汽系统' },
};

const qp = new URLSearchParams(location.search);
let currentTheme = localStorage.getItem('energy-theme') || (matchMedia('(prefers-color-scheme:dark)').matches ? 'dark' : 'light');
let currentMode = qp.get('mode') === 'sim' ? 'sim' : 'real';
let currentRealPlant = Object.hasOwn(REAL_PLANTS, qp.get('plant')) ? qp.get('plant') : 'OPSD_DE';
let currentForecast = (qp.get('forecast') || qp.get('mode')) === 'auto' ? 'auto' : 'baseline';
let replaySelection = {site: qp.get('site'), date: qp.get('date'), view: qp.get('view') === 'shift' ? 'shift' : null,
  scenario: qp.get('view') === 'shift' ? qp.get('scenario') : null};
let currentPillar = qp.get('pillar') || qp.get('sim') || (qp.get('site') ? 'replay' : 'diagnostics');
if (!['diagnostics', 'report', 'dash', 'replay'].includes(currentPillar)) currentPillar = 'diagnostics';
if (currentMode === 'sim' && currentPillar === 'replay') currentPillar = 'diagnostics';

let replayModule;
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
  if (pillar === 'replay') return location.href;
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

async function ensureOpsdLoaded() {
  try {
    if (!replayModule) {
      const { setupLanguage } = await import('./locale.js');
      if (currentPillar !== 'replay') return;
      setupLanguage(true);
      replayModule = await import('./electricity.js');
    }
    replayModule.selectForecast(currentForecast);
  } catch {
    // Browsers cache failed module imports for this document. Reload at the selected URL.
    const message = document.createElement('p');
    message.textContent = '回放加载失败，请检查服务后重试。 / Unable to load replay.';
    const retry = document.createElement('button');
    retry.id = 'retryReplayBtn';
    retry.textContent = '重新加载 / Retry';
    retry.onclick = () => location.reload();
    const notice = document.createElement('div');
    notice.className = 'replay-loading';
    notice.append(message, retry);
    $('electricity').replaceChildren(notice);
  }
}

window.addEventListener('opsd-selection', ({detail}) => {
  replaySelection = {site: detail.site, date: detail.date, view: detail.view, scenario: detail.scenario};
  if (currentPillar !== 'replay') return;
  currentForecast = detail.forecast;
  $('forecastSelect').value = currentForecast;
  updateUrl();
  $('openRaw').href = location.href;
  $('openDiagnostics').href = rawUrl('diagnostics', 'OPSD_DE');
});

function fadeIn(el) {
  el.classList.remove('panel-fade');
  void el.offsetWidth;
  el.classList.add('panel-fade');
}

function updateUrl() {
  const u = new URL(location.href);
  u.searchParams.set('mode', currentMode);
  for (const [field, value] of Object.entries(replaySelection)) {
    if (currentPillar === 'replay' && value) u.searchParams.set(field, value);
    else u.searchParams.delete(field);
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

async function renderView() {
  const isSim = currentMode === 'sim';
  if (isSim && currentPillar === 'replay') currentPillar = 'diagnostics';
  if (currentPillar === 'replay') currentRealPlant = 'OPSD_DE';
  const pid = activePlantId();
  updateUrl();
  $('openDiagnostics').href = rawUrl('diagnostics', pid);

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
    document.title = '德国 OPSD · 24h 电表回放 | EnergyTrace';
    await ensureOpsdLoaded();
    if (currentPillar === 'replay') window.dispatchEvent(new Event('resize'));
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
      if (loadedKind === 'diagnostics' && frame.contentDocument?.documentElement.dataset.plantReady) {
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
      const targetKind = `report:${pid}:${pid === 'OPSD_DE' ? currentForecast : 'baseline'}`;
      if (loadedKind === targetKind && frame.getAttribute('src')) {
        // Keep the selected dates and workshops when switching views.
        let toggled = false;
        try {
          const displayed = new URL(frame.contentWindow.location.href);
          const target = new URL(iframeUrl(currentPillar, pid, currentTheme), location.href);
          // The previous forecast can still be visible while the new document loads.
          if (displayed.pathname !== target.pathname ||
              displayed.searchParams.get('forecast') !== target.searchParams.get('forecast')) {
            throw new Error('Report navigation still in progress');
          }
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


}

$('plantLink').onclick = () => {
  currentMode = 'sim';
  renderView();
};
$('publicLink').onclick = () => {
  currentMode = 'real';
  renderView();
};
$('realPlantSelect').onchange = e => {
  const val = e.target.value;
  if (Object.hasOwn(REAL_PLANTS, val)) {
    currentRealPlant = val;
    currentMode = 'real';
    renderView();
  }
};
if ($('forecastSelect')) {
  $('forecastSelect').onchange = e => {
    currentForecast = e.target.value === 'auto' ? 'auto' : 'baseline';
    renderView();
  };
}
document.querySelectorAll('[data-pillar]').forEach(btn => {
  btn.onclick = () => {
    currentPillar = btn.dataset.pillar;
    renderView();
  };
});

// Keep header synced if iframe posts back plant/forecast change
window.addEventListener('message', event => {
  if (event.origin !== location.origin || event.source !== $('workFrame').contentWindow ||
      currentPillar !== 'diagnostics' || !event.data) return;
  if (event.data.type === 'diagnostics-plant-changed' && event.data.plantId) {
    const pid = event.data.plantId;
    if (pid === 'P01') {
      currentMode = 'sim';
    } else if (Object.hasOwn(REAL_PLANTS, pid)) {
      currentMode = 'real';
      currentRealPlant = pid;
    } else return;
    if (event.data.forecast === 'auto' || event.data.forecast === 'baseline') {
      currentForecast = event.data.forecast;
    }
    loadedPlant = pid;
    loadedForecast = currentForecast;
    renderView();
  }
});

await renderView();

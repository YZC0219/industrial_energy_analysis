const english = new URLSearchParams(location.search).get('lang') === 'en';
export const t = (zh, en) => english ? en : zh;
export const hh = i => String(i).padStart(2, '0') + ':00';
export const windowLabel = h => hh(h) + '–' + hh(h+1);

export function setupLanguage(online) {
  const $ = id => document.getElementById(id);
  document.documentElement.lang = t('zh-CN','en');
  document.title = t('真实工厂 · 购电回放','Grid imports · OPSD') + ' | EnergyTrace';
  $('source').textContent = t('OPSD 公开数据', 'OPSD archive');
  const button = $('language');
  button.hidden = false;
  button.textContent = t('EN', '中文');
  button.setAttribute('aria-label', t('Switch to English', '切换为中文'));
  button.onclick = () => {
    const url = new URL(location.href);
    url.searchParams.set('lang', t('en', 'zh'));
    location.assign(url);
  };
  if (!english) return;
  const isButtons = $('plantLink')?.tagName === 'BUTTON';
  $('publicLink').textContent = 'Real sites';
  if (!isButtons) {
    $('publicLink').href = online ? './?lang=en' : '/decisions?source=opsd&lang=en';
  }
  $('plantLink').textContent = isButtons ? 'Simulated' : (online ? 'Report ↗' :
    $('plantLink').textContent === '模拟工厂' ? 'Demo' : 'Local');
  $('theme').title = 'Switch theme';
  $('theme').setAttribute('aria-label', 'Switch theme');
  $('electricity').setAttribute('aria-label', 'Industrial grid imports');
  document.querySelector('.origins')?.setAttribute('aria-label', 'Data source');
  document.querySelector('.brand')?.setAttribute('aria-label', 'EnergyTrace');
  document.querySelector('nav')?.setAttribute('aria-label', 'Navigation');
  if (!online || isButtons) {
    const plants = $('multiPlant');
    if (plants) {
      plants.setAttribute('aria-label', 'Plant workspace');
      plants.firstChild.textContent = 'Plants';
      plants.querySelector('span').textContent = ' ↗';
    }
    const diag = $('openDiagnostics') || document.querySelector('[href="/diagnostics"]');
    if (diag) diag.textContent = 'Diagnostics ↗';
    const apps = document.querySelector('[href="/applications"]') || document.querySelector('nav [href="/"]');
    if (apps) apps.textContent = 'Apps ↗';
  }
}

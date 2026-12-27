const $ = id => document.getElementById(id);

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

// New document on each source change. Never reuse an incident, task, or in-flight request.
const online = document.body.hasAttribute('data-static');
const publicView = online || new URLSearchParams(location.search).get('source') === 'opsd';
$(publicView ? 'publicLink' : 'plantLink').setAttribute('aria-current', 'page');
if (publicView) {
  if ($('multiPlant')) $('multiPlant').href = '/opsd/?pillar=replay';
  $('plant')?.remove();
  $('assign')?.remove();
  const {setupLanguage} = await import('./locale.js');
  setupLanguage(online);
  $('electricity').hidden = false;
  await import('./electricity.js');
} else {
  $('electricity').remove();
  $('plant').hidden = false;
  await import('./workspace.js');
}

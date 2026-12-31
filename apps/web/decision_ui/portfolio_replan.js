import {t} from './locale.js';
import {editor, currentView, previewView, referenceHint, historyView} from './portfolio_replan_view.js';

function readConditions(form, frame) {
  const controls = form.elements;
  const collect = key => Object.fromEntries([...form.querySelectorAll(`[data-${key}]`)]
    .filter(input=>input.value !== '').map(input=>[input.dataset[key],input.valueAsNumber]));
  const references = [];
  for (const node of form.querySelectorAll('[data-basis]')) {
    const basis = node.querySelector('[data-source]').value;
    if (!basis) continue;
    const ref = basis === 'manual' ? {
      reported_net_yuan:node.querySelector('[data-net]').valueAsNumber,
      source:node.querySelector('[data-origin]').value.trim()
    } : {field_task_id:basis};
    references.push([frame.items[node.dataset.basis].id,ref]);
  }
  return {
    as_of_day:controls.as_of_day.valueAsNumber, staff_limit:controls.staff_limit.valueAsNumber,
    restore_day:controls.restore_day.disabled || !controls.restore_day.value ? null : controls.restore_day.valueAsNumber,
    ready_days:collect('ready'), remaining_days:collect('remaining'), references:Object.fromEntries(references)
  };
}

export async function openReplan({id, $, page, request, run, back, focus}) {
  const url = '/api/v2/decisions/opsd/portfolio/proposals/'+encodeURIComponent(id)+'/replan';
  async function load(saved=null) {
    const frame = await request('',null,url);
    if (frame?.proposal_id !== id || !Array.isArray(frame.items)) throw new Error('unavailable');
    page(t('执行偏差与动态重排','Execution review & rescheduling'), editor(frame,saved),back);
    $('opMeter').textContent = frame.source === 'custom' ? t('自定义项目','Custom projects') :
      t('德国工业电表 · 组合执行计划','German meters · Portfolio schedule');
    $('rpRefresh').onclick = ()=>run(()=>load());
    focus(saved ? $('rpStatus') : $('opTitle'));
    for (const details of $('opReplan').querySelectorAll('[data-history]')) {
      details.ontoggle = ()=>{
        const host = details.querySelector('div');
        if (details.open && !host.childElementCount) host.innerHTML = historyView(frame,details.dataset.history);
      };
    }
    const form = $('rpControls'), panel = $('rpResult'), status = $('rpStatus');
    if (!form) return;
    const c = form.elements;
    function recovery() {
      const hide = c.staff_limit.valueAsNumber >= frame.policy.staff_limit ||
        c.as_of_day.valueAsNumber >= frame.policy.max_lead_days;
      $('rpRestore').hidden = c.restore_day.disabled = hide;
      c.restore_day.min = c.as_of_day.valueAsNumber + 1;
    }
    recovery();
    for (const node of form.querySelectorAll('[data-basis]')) {
      const source = node.querySelector('[data-source]'), manual = node.querySelector('[data-manual]');
      function toggle() {
        manual.hidden = source.value !== 'manual';
        manual.querySelectorAll('input').forEach(input=>input.disabled=manual.hidden);
        const hint = referenceHint(frame.items[node.dataset.basis],source.value);
        source.setCustomValidity(source.value === 'unavailable' ? hint : '');
        node.querySelector('[data-reference]').textContent = hint;
      }
      source.onchange = toggle;
      toggle();
    }
    let previewed = false;
    form.oninput = form.onchange = ()=>{
      recovery();
      if (!previewed) return;
      previewed = false;
      panel.innerHTML = currentView(frame);
      status.textContent = t('条件已修改，请重新预览。','Inputs changed. Preview again.');
    };
    form.onsubmit = event=>{
      event.preventDefault();
      run(async()=>{
        const body = {revision:frame.revision, conditions:readConditions(form,frame)};
        const plan = await request('/preview',body,url);
        if (plan.proposal_id !== id || plan.revision !== frame.revision) throw new Error('changed_replan');
        previewed = true;
        status.textContent = '';
        panel.innerHTML = previewView(frame,plan);
        focus(panel);
        const confirm = $('rpConfirm');
        if (!confirm) return;
        confirm.onsubmit = e=>{
          e.preventDefault();
          run(async()=>{
            if (!previewed || JSON.stringify(body.conditions) !== JSON.stringify(readConditions(form,frame))) {
              throw new Error('changed_replan');
            }
            const changes = Object.fromEntries(new FormData(confirm));
            const saved = await request('',{...changes,...body,preview_token:plan.preview_token},url);
            previewed = false;
            confirm.remove();
            status.textContent = t('调整已保存。正在更新进度。','Saved. Reloading progress.');
            await load(saved.revision);
          });
        };
      });
    };
  }
  await load();
}

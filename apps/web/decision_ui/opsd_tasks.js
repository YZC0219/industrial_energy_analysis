// Loaded on demand by the local decision platform. No browser storage or public writes.
import {t} from './locale.js';
import {configureEvidence} from './window_view.js';
import {portfolioView, exportObservations} from './portfolio_view.js';
import {scheduleView} from './portfolio_plan_view.js';
import {executionSection, portfolioOptView, exportPortfolioCsv, exportPortfolioJson} from './portfolio_opt_view.js';
import {comparisonCurve} from './curves.js';
import {assignForm, actionForm, comparison, taskDetail, taskList} from './task_view.js';

const messages = {
  forbidden:t('当前账号不能执行此操作。','Your account cannot perform this action.'),
  unavailable:t('台账暂时无法访问。请重新打开并检查最新记录。','Ledger unavailable. Reopen it to check the latest record.'),
  changed_priority:t('排序依据或选中的方案已变化，请重新比较。','The comparison or selection changed. Compare the plans again.'),
  changed_plan:t('方案或数据已改变，关闭台账并重新计算。','The plan or its inputs changed. Close this window and recalculate.'),
  changed_review:t('读数已变化，请重新预览。','Readings changed. Preview the comparison again.'),
  conflict:t('任务已更新，请返回台账刷新。','The task changed. Return to the list to refresh.'),
  invalid_csv:t('请使用 UTF-8 模板，保留表头，按天填满 24 小时。','Keep the UTF-8 template headers and include 24 hours per day.'),
  invalid_meter_date:t('日期须为已结束的 UTC 日，格式 YYYY-MM-DD。','Choose a completed UTC date in YYYY-MM-DD format.'),
  wrong_meter:t('文件中的工厂或电表不一致。请下载当前电表的模板。','Site or meter mismatch. Download the template for this meter.'),
  mixed_intervals:t('逐日填写 0 至 23 时的读数，每小时一行。','Enter hours 0–23 once each per UTC day.'),
  invalid_measurement:t('核对购电量和电价。电量最多六位小数，电价最多四位，均不能为负。','Check non-negative kWh (up to six decimals) and rates (up to four).'),
  unmeasured:t('只能核验实测值，质量列须为 measured。','Use only observed values marked measured.'),
  wrong_weekday:t('请选与基准日相同的星期几。','Use the same day of the week as the baseline.'),
  changeover_in_window:t('整改后的读数须晚于实施日。','The observation must follow the implementation date.'),
  early_due:t('截止日期须晚于基准日。','The due date must follow the baseline.'),
  bad_implementation:t('实施日须在基准日之后，且不能晚于今天。','Use a date after the baseline, no later than today.'),
  no_pair:t('该日缺少完整实测数据，请换一天演练。','Choose a different day with complete readings.'),
  already_assigned:t('这个基准日已有同类任务，请查看台账。','This baseline already has a task of this type. Check the list.'),
  review_day_used:t('这一天已计入另一项任务。请更换核验日，或只保留对比。','This day was already credited. Choose a different date or keep only the comparison.'),
  no_window:t('这段时间缺少完整历史读数。请换日期或缩短演练周期。','Incomplete historical coverage. Change the date or shorten the period.'),
  window_length:t('请上传与核验周期一致的完整天数。','Match the number of complete days to the review period.'),
  invalid_period:t('开始日不能晚于结束日。','The start date must not follow the end date.'),
  need_drivers:t('请补充每日工况表。','Upload the daily conditions file.'),
  baseline_length:t('请提供连续 28、56 或 84 天的基准数据。','Use 28, 56 or 84 consecutive baseline days.'),
  production_unit:t('请确保产量单位非空，两期及每日都一致。','Use one nonempty production unit throughout both periods.'),
  bad_driver_days:t('每日工况须与电表日期一一对应，质量列填 measured。','Match one measured conditions row to each meter date.'),
  bad_temperature:t('请核对日均温度，范围为 −90 至 60 °C，最多三位小数。','Check daily mean temperatures from −90 to 60 °C, up to three decimals.'),
  window_gap:t('日期不连续，请核对缺失日。','Check for missing calendar days.'),
  unreliable_adjustment:t('这段记录无法可靠校正，只能保留对比。','Adjustment is unreliable. Keep the observations without credit.'),
  no_optimal_portfolio:t('未能在时限内确认最优解，请减少候选或收紧项目数上限后重新求解。','Optimality could not be confirmed. Reduce the candidate or project count and retry.'),
  unknown_date:t('所选工厂在这一天都没有电表记录，请换一个日期。','No selected site has meter readings for this date. Choose another day.'),
  no_portfolio_candidates:t('这天缺少可用的工厂预测，请换一天试算。','No site forecasts for this date. Choose another day.'),
  invalid_portfolio_csv_headers:t('CSV 表头不匹配，请先下载标准候选模板再填写。','CSV headers do not match. Download the template first.'),
  invalid_portfolio_csv:t('CSV 字段格式有误，请核对金额（最多两位小数）、整数项和布尔值。','Invalid CSV fields. Check amounts (<=2 decimals), integers and booleans.'),
  empty_portfolio_csv:t('CSV 中没有有效项目行。','The uploaded CSV has no project rows.'),
  duplicate_candidate_id:t('CSV 中存在重复的项目编号（id），请确保唯一。','Duplicate project ID found in CSV.'),
  too_many_portfolio_projects:t('单次最多导入 100 个候选项目。','At most 100 candidate projects can be imported at once.'),
  changed_portfolio:t('组合条件或计算结果已变化，请重新求解后再提交审批。','Portfolio inputs or results changed. Recalculate before submitting.'),
  empty_portfolio:t('当前组合没有入选项目，无法提交立项审批。','Cannot submit an empty portfolio with zero selected projects.'),
  stale_revision:t('该审批记录已被他人更新，请刷新后重试。','This proposal was updated elsewhere. Refresh and try again.'),
  invalid_transition:t('当前状态不允许执行此审批操作。','This approval action is not allowed in the current state.'),
  already_dispatched:t('该投资组合已下发至各厂台账，无需重复下发。','This portfolio has already been dispatched to site tasks.'),
  custom_portfolio_not_dispatchable:t('10 万元自定义演练立项未绑定真实电表，仅德国三厂已批准组合支持一键下发。','Custom demo proposals are not bound to real OPSD meters and cannot be batch-dispatched.'),
  unsupported_option_preset:t('所选方案预设不受支持，无法下发。','Unsupported plan preset for batch dispatch.'),
  proposal_not_found:t('未找到该组合审批记录。','Portfolio proposal not found.'),
  task_deferred:t('此任务已暂缓，请先在组合重排中恢复。','This task is on hold. Reschedule it in the portfolio first.'),
  replan_link_changed:t('任务与立项记录不一致，请核对原始下发记录。','A task does not match the original dispatch. Check the task links.'),
  changed_replan:t('数据或执行进度已变化，请刷新排期后重新试算。','Execution data changed. Reload the schedule and preview again.'),
  unmatched_field_result:t('核验记录与当前方案不匹配，请重新选择依据。','The field review does not match this plan. Choose another basis.'),
  invalid_restore_day:t('恢复日须晚于当前日，且在审批工期内。','Recovery must follow the current day within the approved window.'),
  need_remaining_days:t('请核对所有在建项目的剩余工期。','Check the remaining days of all ongoing projects.'),
  outside_approval:t('可用人数和日期不得超过审批上限。','Check the approved headcount and time window.'),
  invalid:t('请检查填写内容，必填项不能只含空格。','Check the required fields. Blank entries are invalid.')
};

let current;
export function close() { current?.close(); }

async function readEvidence(data, days) {
  const file = data.get('meterFile');
  if (!file?.size || file.size > 524288) throw new Error('invalid_csv');
  const evidence = {source:data.get('source'), csv:await file.text()};
  if (days>1) {
    const driver = data.get('driverFile');
    if (!driver?.size || driver.size>32768) throw new Error('need_drivers');
    evidence.drivers = {source:data.get('driverSource'),csv:await driver.text()};
  }
  return evidence;
}

function toggle(node, visible) {
  node.hidden = !visible;
  node.querySelectorAll('input,select,textarea,button').forEach(el=>el.disabled = !visible);
}

export function open(site, meter, plan, portfolioContext=null) {
  close();
  const dialog = document.createElement('dialog');
  current = dialog;
  dialog.id = 'opDesk';
  dialog.setAttribute('aria-labelledby','opTitle');
  dialog.innerHTML = `<div class="op-top">
    <button id="opBack" type="button" hidden>← ${t('返回','Back')}</button>
    <div><h2 id="opTitle" tabindex="-1"></h2><p id="opMeter"></p></div>
    <button type="button" id="opClose" aria-label="${t('关闭','Close')}">×</button>
  </div>
  <div id="opError" role="alert" hidden></div>
  <div id="opBody"></div>`;
  const $ = id => dialog.querySelector('#'+id);
  const body = $('opBody'), back = $('opBack'), error = $('opError');
  $('opMeter').textContent = meter;
  const base = '/api/v2/decisions/opsd/'+site+'/tasks';
  const controller = new AbortController();
  let desk, observer, nextFocus, busy = false;
  function plot(item, {review,observation}) {
    const box = $('opCurve');
    const rows = review.daily;
    const draw = rows ? ()=>comparisonCurve(box,
      rows.map(d=>d.corrected_baseline_kwh ?? d.baseline_kwh),rows.map(d=>d.observed_kwh),rows) :
      ()=>comparisonCurve(box,item.snapshot.baseline.hourly_kwh,observation.hourly_kwh);
    draw();
    observer = new ResizeObserver(draw);
    observer.observe(box);
  }
  document.body.append(dialog);
  dialog.onclose = () => {
    observer?.disconnect();
    controller.abort();
    if (current === dialog) current = null;
    dialog.remove();
  };
  $('opClose').onclick = ()=>dialog.close();
  dialog.showModal();

  async function request(path='', data, prefix=base) {
    const res = await fetch(prefix+path, {
      signal:controller.signal, cache:'no-store',
      ...(data ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)} : {})
    });
    if ([401,403].includes(res.status)) throw new Error('forbidden');
    if (!res.ok) {
      const code = (await res.json()).detail;
      throw new Error(Object.hasOwn(messages,code) ? code :
        res.status === 409 ? 'conflict' : res.status === 422 ? 'invalid' : 'unavailable');
    }
    return res.json();
  }

  async function run(action) {
    if (busy || !dialog.open) return;
    error.hidden = true;
    busy = true;
    body.setAttribute('aria-busy','true');
    body.inert = true;
    back.disabled = true;
    try { await action(); }
    catch (err) {
      if (!dialog.open) return;
      error.textContent = messages[err.message] || messages.unavailable;
      error.hidden = false;
      if (!body.children.length) body.innerHTML = `<button class="secondary" id="opRetry">${t('重新读取','Retry')}</button>`;
      if ($('opRetry')) $('opRetry').onclick = ()=>run(action);
    } finally {
      body.removeAttribute('aria-busy');
      body.inert = false;
      back.disabled = false;
      busy = false;
      if (dialog.open && nextFocus?.isConnected) {
        nextFocus.focus({preventScroll:true});
        nextFocus.scrollIntoView({block:'start'});
      }
      nextFocus = null;
    }
  }

  function page(title, html, previous) {
    observer?.disconnect();
    error.hidden = true;
    $('opTitle').textContent = title;
    $('opMeter').textContent = meter;
    back.hidden = !previous;
    back.onclick = ()=>run(previous);
    body.innerHTML = html;
    body.scrollTop = 0;
    $('opTitle').focus({preventScroll:true});
  }

  async function portfolio(query='') {
    const result = await request(query, null, '/api/v2/decisions/opsd/portfolio/summary');
    page(t('跨厂收益汇总','Savings across sites'),portfolioView(result),list);
    $('opMeter').textContent = t('德国工业电表 1–3 · 本地台账','German meters 1–3 · Local ledger');
    $('opDates').onsubmit = e=>{
      e.preventDefault();
      const dates = new URLSearchParams();
      for (const [key,value] of new FormData(e.target)) if (value) dates.set(key,value);
      run(()=>portfolio('?'+dates));
    };
    $('opClear').onclick = ()=>run(()=>portfolio());
    if ($('opDownload')) $('opDownload').onclick = ()=>exportObservations(result);
  }

  let optDefaults, customProjects;
  const lastPortfolio = {};
  async function execution(id) {
    const result = await request('', null, '/api/v2/decisions/opsd/portfolio/proposals/'+encodeURIComponent(id)+'/execution');
    if (result?.proposal_id !== id || !result.expected || !Array.isArray(result.items)) throw new Error('unavailable');
    return result;
  }
  async function portfolioOpt(payload=null, focusId=null) {
    if (!optDefaults) {
      optDefaults = await request('', null, '/api/v2/decisions/opsd/portfolio/optimize/defaults');
      customProjects = structuredClone(optDefaults.enterprise_demo.projects);
    }
    const selection = plan || portfolioContext;
    const reqBody = payload || {
      ...optDefaults.opsd_policy,
      ...(selection?.date_utc ? {date_utc:selection.date_utc, mode:selection.mode || 'auto'} : {})
    };
    const isImport = Boolean(reqBody._csvImport);
    const endpoint = isImport ? '/api/v2/decisions/opsd/portfolio/import-csv' : '/api/v2/decisions/opsd/portfolio/optimize';
    const sendBody = isImport ? (({ _csvImport, ...rest }) => rest)(reqBody) : reqBody;
    const [result, proposalsState] = await Promise.all([
      request('', sendBody, endpoint).catch(async err=>{
        if (payload || err.message !== 'no_portfolio_candidates' || reqBody.date_utc === optDefaults.opsd_policy.date_utc) throw err;
        // Keep the optimizer accessible on days without any historical forecasts.
        const unavailable = reqBody.date_utc;
        Object.assign(sendBody, optDefaults.opsd_policy);
        const fallback = await request('', sendBody, endpoint);
        return {...fallback, fallbackFrom:unavailable};
      }),
      request('', null, '/api/v2/decisions/opsd/portfolio/proposals')
    ]);
    const dispatchedIds = (proposalsState?.items || []).filter(i => i.status === 'dispatched').map(i => i.id);
    const executionMap = {};
    if (dispatchedIds.length) {
      const execs = await Promise.all(
        dispatchedIds.map(id => execution(id).catch(() => null))
      );
      dispatchedIds.forEach((id, idx) => { executionMap[id] = execs[idx]; });
    }
    // Commit editor changes only after a successful response.
    if (result.source === 'custom') customProjects = isImport ? result.projects : sendBody.projects;
    const savedRequest = isImport
      ? { source: 'custom', ...(({ csv, ...rest }) => rest)(sendBody), projects: customProjects }
      : sendBody;
    lastPortfolio[result.source] = savedRequest;
    page(t('跨厂投资组合优化','Cross-plant portfolio optimizer'),portfolioOptView(result,optDefaults,customProjects,proposalsState,executionMap),list);
    $('opMeter').textContent = result.source === 'custom'
      ? t('自定义项目 · 按预算、人员和风险选择组合','Custom projects · Budget, staffing and risk')
      : t('德国工业电表 1–3 · 按历史预测试算','German meters 1–3 · Historical forecasts');

    for (const card of body.querySelectorAll('[data-proposal]')) {
      if (card.dataset.proposal === focusId) nextFocus = card;
      const adjust = card.querySelector('[data-replan]');
      if (adjust) adjust.onclick = ()=>run(async ()=>{
        const {openReplan} = await import('./portfolio_replan.js');
        const id = card.dataset.proposal;
        await openReplan({id, $, page, request, run, back:()=>portfolioOpt(savedRequest,id),
          focus:node=>{ nextFocus = node; }});
      });
      const retry = card.querySelector('.op-reload-exec');
      if (retry) retry.onclick = ()=>run(async ()=>{
        const result = await execution(card.dataset.proposal);
        retry.closest('.op-exec-box').outerHTML = executionSection(result);
        nextFocus = card;
      });
    }

    const form = $('opOptForm');
    function modeHint() {
      $('opOptModeHint').textContent = form.elements.schedule_mode.value === 'staggered'
        ? t('允许同一批人接续施工。所有项目都要在窗口内完工。','Crews may move between projects. All work must finish within the window.')
        : t('所有入选项目从第 1 天开始，用人合计不能超限。','All projects start on day 1. Combined staffing cannot exceed the limit.');
    }
    modeHint();
    const conditions = () => JSON.stringify([...new FormData(form)]);
    const solvedConditions = conditions();
    const refreshState = () => {
      modeHint();
      const dirty = conditions() !== solvedConditions;
      $('opOptDirty').hidden = !dirty;
      $('opOptExportCsv').disabled = $('opOptExportJson').disabled = dirty;
      if ($('opOptProposeBox')) $('opOptProposeBox').hidden = dirty;
      for (const btn of body.querySelectorAll('[data-frontier-budget]')) btn.disabled = dirty;
    };
    form.oninput = form.onchange = refreshState;
    for (const box of body.querySelectorAll('[data-locked-plan]')) {
      box.ontoggle = async () => {
        if (!box.open || box.querySelector('.op-schedule')) return;
        const host = box.querySelector('div');
        host.textContent = t('正在读取…', 'Loading…');
        try {
          const proposal = await request('', null, '/api/v2/decisions/opsd/portfolio/proposals/'+encodeURIComponent(box.dataset.lockedPlan));
          host.innerHTML = scheduleView(proposal.snapshot);
        } catch {
          host.textContent = t('暂时无法读取，收起后可重试。', 'Could not load the saved schedule. Close and reopen to retry.');
        }
      };
    }
    const readForm = (overrideBudget=null) => {
      const fd = new FormData($('opOptForm'));
      const numVal = k => fd.get(k) === '' || fd.get(k) == null ? null : Number(fd.get(k));
      const intVal = numVal;
      const src = fd.get('source');
      const budget = overrideBudget !== null ? overrideBudget : numVal('budget_yuan');
      return src === 'custom' ? {
        source:'custom',
        budget_yuan:budget,
        schedule_mode:fd.get('schedule_mode'),
        risk_penalty_yuan:numVal('risk_penalty_yuan'),
        staff_limit:intVal('staff_limit'),
        max_lead_days:intVal('max_lead_days'),
        max_risk_hours:intVal('max_risk_hours'),
        max_total_risk_hours:intVal('max_total_risk_hours'),
        max_projects:intVal('max_projects'),
        max_payback_runs:intVal('max_payback_runs'),
        projects:customProjects
      } : {
        source:'opsd',
        date_utc:String(fd.get('date_utc')),
        mode:String(fd.get('mode')),
        runs:intVal('runs'),
        budget_yuan:budget,
        schedule_mode:fd.get('schedule_mode'),
        risk_penalty_yuan:numVal('risk_penalty_yuan'),
        staff_limit:intVal('staff_limit'),
        max_lead_days:intVal('max_lead_days'),
        max_payback_runs:intVal('max_payback_runs'),
        max_review_hours:intVal('max_risk_hours'),
        max_total_risk_hours:intVal('max_total_risk_hours'),
        max_projects:intVal('max_projects'),
        confirm_idle:fd.has('confirm_idle')
      };
    };

    $('opOptModeOpsd').onclick = ()=>run(()=>portfolioOpt(lastPortfolio.opsd));
    $('opOptModeCustom').onclick = ()=>run(()=>portfolioOpt(lastPortfolio.custom || {
      source:'custom', ...optDefaults.enterprise_demo.policy, projects:customProjects
    }));
    $('opOptReset').onclick = ()=>{
      if (result.source === 'custom') {
        run(()=>portfolioOpt({source:'custom', ...optDefaults.enterprise_demo.policy, projects:structuredClone(optDefaults.enterprise_demo.projects)}));
      } else {
        run(()=>portfolioOpt({...optDefaults.opsd_policy}));
      }
    };
    $('opOptForm').onsubmit = e=>{ e.preventDefault(); run(()=>portfolioOpt(readForm())); };
    if ($('opOptExportCsv')) $('opOptExportCsv').onclick = ()=>exportPortfolioCsv(result);
    if ($('opOptExportJson')) $('opOptExportJson').onclick = ()=>exportPortfolioJson(result);
    if ($('opOptCsvFile')) {
      $('opOptCsvFile').onchange = async e=>{
        const file = e.target.files?.[0];
        if (!file) return;
        if (file.size > 131072) {
          error.textContent = messages.invalid_portfolio_csv;
          error.hidden = false;
          return;
        }
        if (!form.reportValidity()) return;
        const {source, projects, ...caps} = readForm();
        e.target.value = '';
        run(async ()=>portfolioOpt({_csvImport:true, csv:await file.text(), ...caps}));
      };
    }
    body.querySelectorAll('[data-frontier-budget]').forEach(btn=>{
      btn.onclick = ()=>run(()=>portfolioOpt(readForm(Number(btn.dataset.frontierBudget))));
    });
    body.querySelectorAll('[data-del-project]').forEach(btn=>{
      btn.onclick = ()=>{
        const idx = Number(btn.dataset.delProject);
        if (customProjects.length <= 1 || !form.reportValidity()) return;
        run(()=>portfolioOpt({...readForm(), projects:customProjects.filter((_, i) => i !== idx)}));
      };
    });
    if ($('opOptAddForm')) {
      $('opOptAddForm').onsubmit = e=>{
        e.preventDefault();
        const fd = new FormData(e.target);
        const siteId = String(fd.get('site') || '').trim();
        const groupId = String(fd.get('group') || siteId).trim();
        const title = String(fd.get('title') || '').trim();
        const id = `${siteId}-custom-${Date.now().toString(36).slice(-5)}`;
        const pb = fd.get('payback_runs');
        if (!form.reportValidity()) return;
        const projects = [...customProjects, {
          id, site:siteId, group:groupId, title, title_en:title,
          upfront_yuan:Number(fd.get('upfront_yuan')),
          net_yuan:Number(fd.get('net_yuan')),
          staff:parseInt(String(fd.get('staff')), 10),
          lead_days:parseInt(String(fd.get('lead_days')), 10),
          risk_hours:parseInt(String(fd.get('risk_hours')), 10),
          payback_runs:pb === '' || pb == null ? null : parseInt(String(pb), 10)
        }];
        run(()=>portfolioOpt({...readForm(), projects}));
      };
    }
    if ($('opOptProposeForm')) {
      $('opOptProposeForm').onsubmit = e=>{
        e.preventDefault();
        if (conditions() !== solvedConditions) return refreshState();
        const fd = new FormData(e.target);
        run(async ()=>{
          const proposal = await request('', {
            title: String(fd.get('title') || '').trim(),
            actor: String(fd.get('actor') || '').trim(),
            rationale: String(fd.get('rationale') || '').trim(),
            request: savedRequest,
            portfolio_token: result.portfolio_token
          }, '/api/v2/decisions/opsd/portfolio/proposals');
          await portfolioOpt(savedRequest, proposal.id);
        });
      };
    }
    body.querySelectorAll('.op-prop-form').forEach(form=>{
      form.onsubmit = e=>{
        e.preventDefault();
        const op = e.submitter?.value;
        if (!op) return;
        const fd = new FormData(form);
        const pid = form.dataset.propId;
        const rev = Number(form.dataset.propRev);
        run(async ()=>{
          await request('', {
            operation: op,
            revision: rev,
            actor: String(fd.get('actor') || '').trim(),
            note: String(fd.get('note') || '').trim()
          }, `/api/v2/decisions/opsd/portfolio/proposals/${encodeURIComponent(pid)}/events`);
          await portfolioOpt(savedRequest, pid);
        });
      };
    });
    body.querySelectorAll('.op-dispatch-form').forEach(form=>{
      form.onsubmit = e=>{
        e.preventDefault();
        const fd = new FormData(form);
        const pid = form.dataset.propId;
        const rev = Number(form.dataset.propRev);
        const due = String(fd.get('due_date') || '').trim();
        run(async ()=>{
          await request('', {
            revision: rev,
            actor: String(fd.get('actor') || '').trim(),
            owner: String(fd.get('owner') || '').trim(),
            kind: 'replay',
            window_days: parseInt(String(fd.get('window_days') || '7'), 10),
            ...(due ? { due_date: due } : {}),
            note: String(fd.get('note') || '').trim()
          }, `/api/v2/decisions/opsd/portfolio/proposals/${encodeURIComponent(pid)}/dispatch`);
          await portfolioOpt(savedRequest, pid);
        });
      };
    });
  }

  async function list(offerPlan=false) {
    desk = await request();
    if (offerPlan && plan && desk.can_write) return assign();
    const taskId = portfolioContext?.taskId;
    if (offerPlan && taskId && desk.items.some(item => item.id === taskId))
      return detail(await request('/'+encodeURIComponent(taskId)));
    page(t('整改台账','Meter tasks'),taskList(desk.items,desk.can_write));
    $('opPortfolio').onclick = ()=>run(()=>portfolio());
    $('opPortfolioOpt').onclick = ()=>run(()=>portfolioOpt());
    const entries = body.querySelectorAll('[data-task]');
    entries.forEach(button=>button.onclick = ()=>run(async()=>detail(await request('/'+button.dataset.task))));
    if ($('opFilter')) $('opFilter').onchange = e=>{
      const match = e.target.value;
      entries.forEach(b=>b.hidden = Boolean(match && b.dataset.status !== match));
      $('opNoMatch').hidden = [...entries].some(b=>!b.hidden);
    };
  }

  function assign() {
    page(t('分派整改任务','Assign task'),assignForm(plan,desk.subject),list);
    const form = $('opNew');
    const {kind,due_date:due,window_days:period} = form.elements;
    let chosen = Boolean(plan.window_days);
    function update(resetDate) {
      const field = kind.value === 'field';
      if (!chosen) period.value = field ? '7' : '1';
      const days = +period.value;
      toggle($('opField'),field);
      configureEvidence(form,days,field);
      $('opReplayHint').hidden = field || days>1;
      const hint = $('opPeriodHint');
      hint.hidden = days===1;
      hint.textContent = field ?
        t('分派时用整改前数据建立基准。核验时按观察期产量、气温和电价校正。','Assignment fixes the baseline. Review adjusts for output, temperature and rates.') :
        t(`从 ${plan.date_utc} 开始观察 ${days} 天。前一天为模拟实施日，另取此前 28 天作基准。演练不计收益。`,
          `Observe ${days} days from ${plan.date_utc}. The preceding day is the simulated changeover after a 28-day baseline. Rehearsals earn no credit.`);
      if (resetDate) due.value = field ? desk.today_utc : plan.date_utc;
    }
    kind.onchange = ()=>update(true);
    period.onchange = ()=>{ chosen = true; update(false); };
    update(true);
    form.onsubmit = e=>{
      e.preventDefault();
      const data = new FormData(form);
      run(async()=>{
        const scenario = {date_utc:plan.date_utc,mode:plan.mode,...plan.limits};
        if (plan.price_source==='custom') scenario.prices_yuan_per_kwh = plan.prices_yuan_per_kwh;
        const payload = {scenario,plan_token:plan.plan_token,window_days:+data.get('window_days')};
        if (plan.priority) payload.priority = plan.priority;
        for (const k of ['owner','actor','kind','action','reason','due_date']) payload[k]=data.get(k);
        if (payload.kind==='field') payload.baseline = await readEvidence(data,payload.window_days);
        detail(await request('', payload));
      });
    };
  }

  function detail(item) {
    page(t('整改详情','Task details'),taskDetail(item,desk.can_write),list);
    if (item.events.at(-1).review) plot(item,item.events.at(-1));
    body.querySelectorAll('[data-operation]').forEach(b=>b.onclick = ()=>action(item,b.dataset.operation));
  }

  function action(item, op) {
    page(t('更新任务','Update task'),actionForm(item,op,desk.today_utc,desk.subject),
      async()=>detail(await request('/'+item.id)));
    const form = $('opEvent'), review = op==='review', field = item.kind==='field';
    let checked;
    if (review) toggle($('opConfirm'), false);
    if (review && field) configureEvidence(form,item.window_days,true);
    function resetPreview() {
      checked = null;
      observer?.disconnect();
      $('opResult').replaceChildren();
      toggle($('opConfirm'),false);
      toggle($('opEvidence'),true);
      form.elements.note.value = '';
      if (field) {
        form.elements.comparable.value = '';
        configureEvidence(form,item.window_days,true);
      }
    }
    form.onsubmit = e=>{
      e.preventDefault();
      const data = new FormData(form);
      run(async()=>{
        if (review && !checked) {
          const inputs = {revision:item.revision};
          if (field) inputs.after = await readEvidence(data,item.window_days);
          const result = await request('/'+item.id+'/review', inputs);
          checked = {review_token:result.review_token, ...inputs};
          toggle($('opEvidence'), false);
          $('opResult').innerHTML = comparison(result.review,item.snapshot.baseline,result.observation)+
            (field ? `<button type="button" id="opReplace" class="secondary">${t('更换读数','Change readings')}</button>` : '');
          if (field) $('opReplace').onclick = resetPreview;
          toggle($('opConfirm'),true);
          if (field) {
            const select = form.elements.comparable;
            const blocked = Boolean(result.review.issues?.length);
            select.querySelector('[value="yes"]').disabled = blocked;
            select.value = blocked ? 'no' : '';
          }
          plot(item,result);
          body.scrollTop = 0;
          return;
        }
        const payload = {operation:op, revision:item.revision, actor:data.get('actor'), note:data.get('note'), ...checked};
        if (field && op==='implement') {
          payload.implemented_on = data.get('implemented_on');
          payload.execution_ref = data.get('execution_ref');
        }
        if (field && review) payload.comparable = data.get('comparable') === 'yes';
        detail(await request('/'+item.id+'/events',payload));
      });
    };
  }

  page(t('正在读取台账…','Loading tasks…'),'');
  run(()=>list(true));
}

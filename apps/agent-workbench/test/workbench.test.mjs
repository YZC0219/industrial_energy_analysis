import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Readable } from 'node:stream';
import http from 'node:http';
import { createApp, codexArgs, codexResult, googleAgentArgs, isAntigravityCli, runGit, runProcess, scrubSecrets, validateCodexEffort, validateMaxConcurrency } from '../server.mjs';
import { installedGeminiEntry } from '../gemini-entry.mjs';
const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

async function setup(t, invokeOverride) {
  const dataDir = fs.mkdtempSync(path.join(root, 'data', 'test-'));
  const app = createApp({ dataDir, invokeOverride });
  t.after(async () => { await app.close(); fs.rmSync(dataDir, { recursive: true, force: true }); });
  const request = async (route, method = 'GET', body, extra = {}) => {
    // Exercise the same HTTP handler in-process: also works when sandbox denies loopback sockets.
    const req = Readable.from(body ? [Buffer.from(JSON.stringify(body))] : []);
    req.url = route; req.method = method;
    req.headers = { host: '127.0.0.1:3210', ...(body ? { 'content-type': 'application/json' } : {}) };
    for (const [name, value] of Object.entries(extra)) req.headers[name.toLowerCase()] = value;
    return new Promise((resolve, reject) => {
      const headers = {}; let status = 200;
      const res = { setHeader: (name, value) => headers[name] = value,
        writeHead: (code, values) => { status = code; Object.assign(headers, values); },
        end: output => { try { resolve({ status, headers, data: JSON.parse(output) }); } catch { resolve({ status, headers, data: String(output) }); } } };
      Promise.resolve(app.server.listeners('request')[0](req, res)).catch(reject);
    });
  };
  const project = (await request('/api/projects', 'POST', { name: '测试项目', directory: root, description: '用于测试' })).data;
  return { app, request, project, dataDir };
}
async function waitJob(request, id, expected) {
  for (let i = 0; i < 100; i++) {
    const job = (await request('/api/state')).data.jobs.find(j => j.id === id);
    if (expected.includes(job.status)) return job;
    if (['failed', 'cancelled', 'interrupted'].includes(job.status)) throw new Error(`意外任务状态 ${job.status}: ${job.error}`);
    await new Promise(resolve => setTimeout(resolve, 15));
  }
  throw new Error('任务未及时进入预期状态');
}
test('依序调用真实调度层并传递前序成果，保存可恢复记录', async t => {
  const calls = [];
  const { request, project, dataDir } = await setup(t, async input => { calls.push(input); return `成果-${input.provider}`; });
  const created = await request('/api/jobs', 'POST', { projectId: project.id, goal: '制作成果', steps: [{ roleId: 'architecture', provider: 'gemini' }, { roleId: 'implementation', provider: 'codex' }, { roleId: 'review', provider: 'deepseek' }] });
  assert.equal(created.status, 201);
  const job = await waitJob(request, created.data.id, ['completed']);
  assert.deepEqual(calls.map(c => c.provider), ['gemini', 'codex', 'deepseek']);
  assert.match(calls[0].prompt, /不要运行终端命令/);
  assert.match(calls[1].prompt, /成果-gemini/); assert.match(calls[2].prompt, /成果-codex/);
  assert.match(calls[1].prompt, /只读分析/); assert.equal(job.steps.length, 3);
  assert.equal(JSON.parse(fs.readFileSync(path.join(dataDir, 'state.json'))).jobs[0].status, 'completed');
});
test('队列使用 FIFO，取消排队任务不会调用模型', async t => {
  let release; const calls = [];
  const { request, project } = await setup(t, async ({ job }) => { calls.push(job.goal); if (job.goal === 'first') await new Promise(resolve => release = resolve); return job.goal; });
  const submit = async goal => (await request('/api/jobs', 'POST', { projectId: project.id, goal, steps: [{ roleId: 'review', provider: 'deepseek' }] })).data;
  const first = await submit('first'); await waitJob(request, first.id, ['running']);
  const second = await submit('second'), third = await submit('third'), fourth = await submit('fourth');
  await request(`/api/jobs/${third.id}/cancel`, 'POST', {}); release();
  await waitJob(request, fourth.id, ['completed']);
  assert.deepEqual(calls, ['first', 'second', 'fourth']);
  assert.equal((await waitJob(request, third.id, ['cancelled'])).status, 'cancelled');
  assert.equal((await waitJob(request, second.id, ['completed'])).status, 'completed');
});
test('失败停止后续调用并隐藏错误中的密钥', async t => {
  let calls = 0;
  const { request, project } = await setup(t, async () => { calls++; throw new Error('error SECRET_TEST_KEY'); });
  await request('/api/settings', 'PUT', { deepseekKey: 'SECRET_TEST_KEY', timeoutMinutes: 1 });
  const created = (await request('/api/jobs', 'POST', { projectId: project.id, goal: '失败测试', steps: [{ roleId: 'review', provider: 'deepseek' }, { roleId: 'documentation', provider: 'deepseek' }] })).data;
  const job = await waitJob(request, created.id, ['failed']);
  assert.equal(calls, 1); assert.equal(job.steps[1].status, 'pending'); assert.doesNotMatch(JSON.stringify(job), /SECRET_TEST_KEY/);
});
test('运行任务可取消，不执行下一阶段', async t => {
  let calls = 0;
  const { request, project } = await setup(t, async ({ signal }) => {
    calls++; await new Promise((resolve, reject) => signal.addEventListener('abort', () => reject(signal.reason), { once: true }));
  });
  const job = (await request('/api/jobs', 'POST', { projectId: project.id, goal: 'cancel', steps: [{ roleId: 'review', provider: 'deepseek' }, { roleId: 'documentation', provider: 'deepseek' }] })).data;
  await waitJob(request, job.id, ['running']); await request(`/api/jobs/${job.id}/cancel`, 'POST', {});
  assert.equal((await waitJob(request, job.id, ['cancelled'])).status, 'cancelled'); assert.equal(calls, 1);
});
function isolateKey(t) {
  const original = process.env.DEEPSEEK_API_KEY;
  delete process.env.DEEPSEEK_API_KEY;
  t.after(() => {
    if (original === undefined) delete process.env.DEEPSEEK_API_KEY;
    else process.env.DEEPSEEK_API_KEY = original;
  });
}

test('密钥不出现在状态响应，非法设置不部分生效', async t => {
  isolateKey(t);
  const { request } = await setup(t, async () => 'ok');
  assert.equal((await request('/api/settings', 'PUT', { deepseekKey: 'PRIVATE_KEY', deepseekModel: 'deepseek-chat', timeoutMinutes: 5 })).status, 200);
  const state = (await request('/api/state')).data;
  assert.equal(state.settings.hasDeepseekKey, true); assert.doesNotMatch(JSON.stringify(state), /PRIVATE_KEY/);
  assert.equal((await request('/api/settings', 'PUT', { deepseekModel: 'bad', timeoutMinutes: -1 })).status, 400);
  assert.equal((await request('/api/state')).data.settings.deepseekModel, 'deepseek-chat');
  await request('/api/settings', 'PUT', { clearKey: true, timeoutMinutes: 5 });
  assert.equal((await request('/api/state')).data.settings.hasDeepseekKey, false);
});
test('拒绝跨站请求、路径穿越和不存在的项目目录', async t => {
  const { request } = await setup(t, async () => 'ok');
  assert.equal((await request('/api/projects', 'POST', { name: 'bad', directory: root }, { Origin: 'https://example.com' })).status, 403);
  assert.equal((await request('/api/projects', 'POST', { name: 'bad', directory: path.join(root, 'does-not-exist') })).status, 400);
  assert.equal((await request('/api/state', 'GET', undefined, { Host: 'evil.example:3210' })).status, 403);
  assert.equal((await request('/data/settings.json')).status, 404);
});
test('清空本地密钥后仍能使用环境配置，状态响应不包含密钥', async t => {
  isolateKey(t);
  process.env.DEEPSEEK_API_KEY = 'ENV_TEST_KEY';
  const { request } = await setup(t, async () => 'ok');
  await request('/api/settings', 'PUT', { deepseekKey: 'LOCAL_TEST_KEY', timeoutMinutes: 5 });
  const cleared = await request('/api/settings', 'PUT', { clearKey: true, timeoutMinutes: 5 });
  assert.equal(cleared.status, 200);
  const state = (await request('/api/state')).data;
  assert.equal(state.settings.hasDeepseekKey, true);
  assert.doesNotMatch(JSON.stringify([cleared.data, state]), /ENV_TEST_KEY|LOCAL_TEST_KEY/);
});

test('Codex JSONL 解析最终消息和显式失败', () => {
  assert.equal(codexResult('{"type":"item.completed","item":{"type":"agent_message","text":"done"}}\n'), 'done');
  assert.throws(() => codexResult('{"type":"turn.failed","error":{"message":"failed"}}'), /failed/);
  assert.throws(() => codexResult('invalid output'), /未返回/);
});
test('Gemini 启动路径遵循包的 bin 声明', () => {
  const directory = path.join(root, 'tools/node_modules/@google/gemini-cli');
  if (!fs.existsSync(path.join(directory, 'package.json'))) return;
  const metadata = JSON.parse(fs.readFileSync(path.join(directory, 'package.json'), 'utf8'));
  assert.equal(installedGeminiEntry(), path.resolve(directory, metadata.bin.gemini));
});
test('生产 handler 提供网页资源，拒绝访问设置文件', async t => {
  const { request } = await setup(t, async () => 'ok');
  const html = await request('/');
  assert.equal(html.status, 200); assert.match(html.data, /Agent 工作台/);
  assert.match(html.headers['Content-Type'], /text\/html/);
  assert.match((await request('/app.js')).data, /function renderExecution/);
  assert.match((await request('/style.css')).data, /@media/);
  assert.equal((await request('/server.mjs')).status, 404);
});
test('Antigravity CLI 通过 stdin 传参且不使用 -p，旧版 Gemini CLI 保留兼容参数', () => {
  assert.equal(isAntigravityCli('D:\\tools\\agy.exe'), true);
  assert.equal(isAntigravityCli('/usr/local/bin/agy'), true);
  assert.equal(isAntigravityCli('D:\\tools\\strategy.exe'), false);
  const agyArgs = googleAgentArgs('D:\\tools\\agy.exe');
  assert.deepEqual(agyArgs, ['--input-format', 'text', '--output-format', 'json', '--mode', 'plan']);
  assert.equal(agyArgs.includes('-p'), false);
  const legacyArgs = googleAgentArgs('D:\\tools\\node_modules\\@google\\gemini-cli\\bundle\\gemini.js');
  assert.equal(legacyArgs[0], '-p');
  assert.ok(legacyArgs.includes('--approval-mode'));
});
test('进程适配器通过 stdin 传递 Unicode 任务，无 shell 展开', async () => {
  const output = await runProcess(process.execPath, ['-e', 'process.stdin.setEncoding("utf8"); let s=""; process.stdin.on("data",d=>s+=d); process.stdin.on("end",()=>process.stdout.write(s));'], { cwd: root, input: '中文任务 $(never-execute) `literal`' });
  assert.equal(output, '中文任务 $(never-execute) `literal`');
});

async function listenApp(t, options = {}) {
  const dataDir = fs.mkdtempSync(path.join(root, 'data', 'test-sse-'));
  const app = createApp({ dataDir, ...options });
  await new Promise(resolve => app.server.listen(0, '127.0.0.1', resolve));
  const { port } = app.server.address();
  t.after(async () => { await app.close(); fs.rmSync(dataDir, { recursive: true, force: true }); });
  return { app, port, dataDir };
}

function openSse(port, headers = {}) {
  return new Promise((resolve, reject) => {
    const events = [];
    let buf = '';
    const req = http.request({ host: '127.0.0.1', port, path: '/api/events', method: 'GET', headers: { Host: `127.0.0.1:${port}`, ...headers } }, res => {
      res.setEncoding('utf8');
      res.on('data', chunk => {
        buf += chunk;
        let idx;
        while ((idx = buf.indexOf('\n\n')) !== -1) {
          const raw = buf.slice(0, idx); buf = buf.slice(idx + 2);
          let event = 'message', data = '';
          for (const line of raw.split('\n')) {
            if (line.startsWith('event:')) event = line.slice(6).trim();
            if (line.startsWith('data:')) data += line.slice(5).trim();
          }
          try { events.push({ event, data: JSON.parse(data) }); } catch { events.push({ event, data }); }
        }
      });
      resolve({ req, res, events, close: () => { req.destroy(); res.destroy(); } });
    });
    req.on('error', reject);
    req.end();
  });
}

async function waitFor(predicate, timeoutMs = 3000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    if (predicate()) return;
    await new Promise(r => setTimeout(r, 15));
  }
  throw new Error('等待条件超时');
}

test('SSE 真实连接：首包快照、任务未结束前实时日志、心跳清理与优雅关闭', async t => {
  let release;
  const { app, port } = await listenApp(t, {
    sseHeartbeatMs: 40,
    invokeOverride: async ({ onLog }) => {
      onLog('LIVE_MIDFLIGHT_LOG_LINE');
      await new Promise(resolve => { release = resolve; });
      return 'FINAL_RESULT';
    },
  });
  const projRes = await fetch(`http://127.0.0.1:${port}/api/projects`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: 'SSE项目', directory: root, description: 'test' }),
  });
  const proj = await projRes.json();

  const sse = await openSse(port);
  assert.equal(sse.res.statusCode, 200);
  assert.match(sse.res.headers['content-type'], /text\/event-stream/);
  await waitFor(() => sse.events.some(e => e.event === 'state'));
  assert.equal(app.broker.stats().clients, 1);
  assert.equal(app.broker.stats().heartbeatActive, true);

  // Submit job and verify mid-flight job.log arrives BEFORE release()!
  const jobRes = await fetch(`http://127.0.0.1:${port}/api/jobs`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projectId: proj.id, goal: '流式测试', steps: [{ roleId: 'review', provider: 'deepseek' }] }),
  });
  assert.equal(jobRes.status, 201);
  await waitFor(() => sse.events.some(e => e.event === 'job.log' && e.data.entry?.text === 'LIVE_MIDFLIGHT_LOG_LINE'));
  assert.ok(sse.events.some(e => e.event === 'job.updated'));
  release();
  await waitFor(() => sse.events.some(e => e.event === 'job.updated' && e.data.job?.status === 'completed'));

  // Active SSE client must NOT hang app.close(), and close() must be idempotent + clear heartbeat!
  const t0 = Date.now();
  await app.close();
  await app.close();
  assert.ok(Date.now() - t0 < 1000);
  assert.equal(app.broker.stats().clients, 0);
  assert.equal(app.broker.stats().heartbeatActive, false);
  sse.close();
});

test('SSE 并发上限（超过返回 429）、跨站 Origin 拒绝与断连自动释放', async t => {
  const { app, port } = await listenApp(t, { maxSseClients: 2, sseHeartbeatMs: 5000, invokeOverride: async () => 'ok' });
  const c1 = await openSse(port);
  const c2 = await openSse(port);
  await waitFor(() => app.broker.stats().clients === 2);

  const c3 = await openSse(port);
  assert.equal(c3.res.statusCode, 429);
  c3.close();

  const cross = await openSse(port, { Origin: 'https://evil.example' });
  assert.equal(cross.res.statusCode, 403);
  cross.close();

  c1.close();
  await waitFor(() => app.broker.stats().clients === 1);
  const c4 = await openSse(port);
  assert.equal(c4.res.statusCode, 200);
  c2.close(); c4.close();
  await waitFor(() => app.broker.stats().clients === 0 && app.broker.stats().heartbeatActive === false);
});

test('双密钥脱敏覆盖 REST、SSE 日志、步骤结果与错误信息', async t => {
  isolateKey(t);
  process.env.DEEPSEEK_API_KEY = 'ENV_SUPER_SECRET_999';
  const { port } = await listenApp(t, {
    sseHeartbeatMs: 5000,
    invokeOverride: async ({ onLog }) => {
      onLog('leak ENV_SUPER_SECRET_999 and LOCAL_SUPER_SECRET_888');
      return 'result ENV_SUPER_SECRET_999 LOCAL_SUPER_SECRET_888';
    },
  });
  await fetch(`http://127.0.0.1:${port}/api/settings`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ deepseekKey: 'LOCAL_SUPER_SECRET_888', timeoutMinutes: 5 }),
  });
  const proj = await (await fetch(`http://127.0.0.1:${port}/api/projects`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: '脱敏项目', directory: root, description: 'test' }),
  })).json();
  const sse = await openSse(port);
  await waitFor(() => sse.events.some(e => e.event === 'state'));
  await fetch(`http://127.0.0.1:${port}/api/jobs`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projectId: proj.id, goal: '双密钥测试', steps: [{ roleId: 'review', provider: 'deepseek' }] }),
  });
  await waitFor(() => sse.events.some(e => e.event === 'job.updated' && e.data.job?.status === 'completed'));
  const st = await (await fetch(`http://127.0.0.1:${port}/api/state`)).text();
  const combined = st + JSON.stringify(sse.events);
  assert.doesNotMatch(combined, /ENV_SUPER_SECRET_999|LOCAL_SUPER_SECRET_888/);
  assert.match(combined, /\[密钥已隐藏\]/);
  assert.equal(scrubSecrets('prefix SECRET_AB suffix', ['SECRET', 'SECRET_AB']), 'prefix [密钥已隐藏] suffix');
  sse.close();
});

test('Codex 推理强度严格白名单与防 TOML 注入', async t => {
  assert.equal(validateCodexEffort(''), '');
  assert.equal(validateCodexEffort('high'), 'high');
  for (const bad of ['high ', ' high', 'high\n', 'xhigh', 'LOW', 123, null, {}, []]) {
    assert.throws(() => validateCodexEffort(bad), /无效/);
  }
  const plain = codexArgs('C:\\codex.exe', { allowWrite: false, reasoningEffort: '' });
  assert.equal(plain.args.some(a => a.includes('model_reasoning_effort')), false);
  const high = codexArgs('C:\\codex.exe', { allowWrite: false, reasoningEffort: 'high' });
  assert.ok(high.args.includes('model_reasoning_effort="high"'));

  const { request } = await setup(t, async () => 'ok');
  assert.equal((await request('/api/settings', 'PUT', { codexReasoningEffort: 'high', timeoutMinutes: 5 })).status, 200);
  assert.equal((await request('/api/state')).data.settings.codexReasoningEffort, 'high');
  assert.equal((await request('/api/settings', 'PUT', { codexReasoningEffort: 'high\nevil=1', deepseekModel: 'should-not-apply', timeoutMinutes: 5 })).status, 400);
  assert.equal((await request('/api/state')).data.settings.deepseekModel, 'deepseek-chat');
});

test('React web/dist 静态托管安全边界：允许合法构建产物，拒绝路径穿越并保持传统路由兼容', async t => {
  const fakeDist = fs.mkdtempSync(path.join(root, 'data', 'test-dist-'));
  fs.mkdirSync(path.join(fakeDist, 'assets'), { recursive: true });
  fs.writeFileSync(path.join(fakeDist, 'index.html'), '<!doctype html><title>Agent 工作台 React</title><script type="module" src="/assets/app.js"></script>');
  fs.writeFileSync(path.join(fakeDist, 'assets', 'app.js'), 'console.log("ok");');
  t.after(() => fs.rmSync(fakeDist, { recursive: true, force: true }));

  const { port } = await listenApp(t, { webDistDir: fakeDist, invokeOverride: async () => 'ok' });
  const home = await fetch(`http://127.0.0.1:${port}/`);
  assert.equal(home.status, 200);
  assert.match(await home.text(), /Agent 工作台 React/);
  const asset = await fetch(`http://127.0.0.1:${port}/assets/app.js`);
  assert.equal(asset.status, 200);
  assert.match(asset.headers.get('cache-control') || '', /immutable/);
  assert.equal((await fetch(`http://127.0.0.1:${port}/app.js`)).status, 200);
  assert.equal((await fetch(`http://127.0.0.1:${port}/legacy`)).status, 200);

  // Raw path traversal before URL normalization must be rejected with 404
  const rawStatus = await new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: '/assets/%2e%2e/server.mjs', method: 'GET' }, res => { res.resume(); resolve(res.statusCode); });
    req.on('error', reject); req.end();
  });
  assert.equal(rawStatus, 404);
});

test('maxConcurrency 严格白名单（1..4）且非法配置不部分生效', async t => {
  assert.equal(validateMaxConcurrency(1), 1);
  assert.equal(validateMaxConcurrency(4), 4);
  for (const bad of [0, 5, -1, 1.5, '2', null, {}]) {
    assert.throws(() => validateMaxConcurrency(bad), /并发/);
  }
  const { request } = await setup(t, async () => 'ok');
  assert.equal((await request('/api/settings', 'PUT', { maxConcurrency: 3, timeoutMinutes: 5 })).status, 200);
  assert.equal((await request('/api/state')).data.settings.maxConcurrency, 3);
  assert.equal((await request('/api/settings', 'PUT', { maxConcurrency: 9, deepseekModel: 'bad', timeoutMinutes: 5 })).status, 400);
  assert.equal((await request('/api/state')).data.settings.deepseekModel, 'deepseek-chat');
});

test('多任务 Worker Pool：maxConcurrency=2 时双任务真并发，第 3 个排队并推送 runtime.updated', async t => {
  let active = 0, peak = 0;
  const releases = [];
  const { app, port } = await listenApp(t, {
    sseHeartbeatMs: 5000,
    invokeOverride: async ({ job }) => {
      active += 1;
      peak = Math.max(peak, active);
      await new Promise(resolve => releases.push(() => { active -= 1; resolve(); }));
      return `done-${job.goal}`;
    },
  });
  await fetch(`http://127.0.0.1:${port}/api/settings`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ maxConcurrency: 2, timeoutMinutes: 5 }),
  });
  const proj = await (await fetch(`http://127.0.0.1:${port}/api/projects`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: '并发项目', directory: root, description: 'test' }),
  })).json();
  const sse = await openSse(port);
  await waitFor(() => sse.events.some(e => e.event === 'state'));

  const submit = async goal => (await fetch(`http://127.0.0.1:${port}/api/jobs`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projectId: proj.id, goal, steps: [{ roleId: 'review', provider: 'deepseek' }] }),
  })).json();

  const j1 = await submit('j1'), j2 = await submit('j2'), j3 = await submit('j3');
  await waitFor(() => releases.length === 2);
  assert.equal(peak, 2);
  const mid = await (await fetch(`http://127.0.0.1:${port}/api/state`)).json();
  assert.equal(mid.runtime.activeCount, 2);
  assert.equal(mid.runtime.queuedCount, 1);
  assert.equal(mid.jobs.find(j => j.id === j3.id).status, 'queued');
  assert.ok(sse.events.some(e => e.event === 'runtime.updated' && e.data.activeCount === 2));

  releases.shift()();
  await waitFor(() => releases.length === 2);
  releases.shift()(); releases.shift()();
  await waitFor(() => sse.events.filter(e => e.event === 'job.updated' && e.data.job?.status === 'completed').length === 3);
  assert.equal(j1.status, 'queued'); assert.equal(j2.status, 'queued');
  sse.close();
  await app.close();
});

test('目录写锁：无 worktree 的同目录写任务严格串行，且同 stage 多写步骤提交被拒', async t => {
  let activeWrite = 0, peakWrite = 0;
  const releases = [];
  const { request, project } = await setup(t, async ({ job }) => {
    if (job.allowWrite) {
      activeWrite += 1; peakWrite = Math.max(peakWrite, activeWrite);
      await new Promise(resolve => releases.push(() => { activeWrite -= 1; resolve(); }));
    }
    return 'ok';
  });
  await request('/api/settings', 'PUT', { maxConcurrency: 3, timeoutMinutes: 5 });

  // P0-02: >1 writable step in same stage without worktree MUST be rejected (400)
  const bad = await request('/api/jobs', 'POST', {
    projectId: project.id, goal: 'unsafe-parallel-write', allowWrite: true, useWorktree: false,
    steps: [
      { roleId: 'implementation', provider: 'codex', stage: 0, lane: 'be' },
      { roleId: 'implementation', provider: 'codex', stage: 0, lane: 'fe' },
    ],
  });
  assert.equal(bad.status, 400);

  // Two raw write jobs on the same directory MUST serialize even when maxConcurrency=3
  const w1 = (await request('/api/jobs', 'POST', {
    projectId: project.id, goal: 'w1', allowWrite: true, useWorktree: false,
    steps: [{ roleId: 'implementation', provider: 'codex' }],
  })).data;
  const w2 = (await request('/api/jobs', 'POST', {
    projectId: project.id, goal: 'w2', allowWrite: true, useWorktree: false,
    steps: [{ roleId: 'implementation', provider: 'codex' }],
  })).data;
  await waitFor(() => releases.length === 1);
  // Also submit a read-only job on the same dir -> MUST run concurrently without being blocked!
  const ro = (await request('/api/jobs', 'POST', {
    projectId: project.id, goal: 'ro', allowWrite: false,
    steps: [{ roleId: 'review', provider: 'deepseek' }],
  })).data;
  await waitJob(request, ro.id, ['completed']);
  assert.equal(peakWrite, 1);

  releases.shift()();
  await waitJob(request, w1.id, ['completed']);
  await waitFor(() => releases.length === 1);
  releases.shift()();
  await waitJob(request, w2.id, ['completed']);
  assert.equal(peakWrite, 1);
});

test('任务内同 stage 多泳道真并行（屏障验证）并按输入顺序扇入汇聚至审查阶段，review 恒只读', async t => {
  let arrived = 0, releaseBarrier;
  const barrier = new Promise(resolve => { releaseBarrier = resolve; });
  const seen = [];
  const { request, project } = await setup(t, async ({ step, prompt, writable }) => {
    seen.push({ lane: step.lane, stage: step.stage, writable, prompt });
    if (step.stage === 1) {
      arrived += 1;
      if (arrived === 2) releaseBarrier();
      await barrier;
      return `LANE_OUT_${step.lane}`;
    }
    return `STAGE_${step.stage}_OK`;
  });

  const created = await request('/api/jobs', 'POST', {
    projectId: project.id, goal: 'parallel-lanes', allowWrite: true, useWorktree: false,
    steps: [
      { roleId: 'architecture', provider: 'gemini', stage: 0, lane: 'arch' },
      { roleId: 'implementation', provider: 'deepseek', stage: 1, lane: 'backend' },
      { roleId: 'testing', provider: 'deepseek', stage: 1, lane: 'tests' },
      { roleId: 'review', provider: 'codex', stage: 2, lane: 'final' },
    ],
  });
  assert.equal(created.status, 201);
  const done = await waitJob(request, created.data.id, ['completed']);
  assert.equal(arrived, 2);
  const reviewCall = seen.find(s => s.lane === 'final');
  assert.equal(reviewCall.writable, false); // P1-07: review NEVER gets write permission
  assert.match(reviewCall.prompt, /LANE_OUT_backend/);
  assert.match(reviewCall.prompt, /LANE_OUT_tests/);
  assert.ok(reviewCall.prompt.indexOf('LANE_OUT_backend') < reviewCall.prompt.indexOf('LANE_OUT_tests'));
  assert.equal(done.steps.every(s => s.status === 'completed'), true);
});

test('取消并行 stage 同时中止全部兄弟泳道', async t => {
  let abortedCount = 0, started = 0;
  const { request, project } = await setup(t, async ({ signal }) => {
    started += 1;
    await new Promise((_, reject) => signal.addEventListener('abort', () => { abortedCount += 1; reject(signal.reason); }, { once: true }));
  });
  const job = (await request('/api/jobs', 'POST', {
    projectId: project.id, goal: 'cancel-parallel',
    steps: [
      { roleId: 'implementation', provider: 'deepseek', stage: 0, lane: 'a' },
      { roleId: 'testing', provider: 'deepseek', stage: 0, lane: 'b' },
      { roleId: 'review', provider: 'codex', stage: 1, lane: 'c' },
    ],
  })).data;
  await waitFor(() => started === 2);
  await request(`/api/jobs/${job.id}/cancel`, 'POST', {});
  const cancelled = await waitJob(request, job.id, ['cancelled']);
  assert.equal(abortedCount, 2);
  assert.equal(cancelled.steps[2].status, 'pending');
});

test('真实 Git 仓库 Worktree 并行隔离开发与保守清理（脏目录保留、干净目录移除、主仓零改动）', async t => {
  const repoDir = fs.mkdtempSync(path.join(root, 'data', 'test-git-repo-'));
  t.after(() => fs.rmSync(repoDir, { recursive: true, force: true }));
  await runGit(['init'], { cwd: repoDir });
  await runGit(['config', 'user.email', 'test@energytrace.local'], { cwd: repoDir });
  await runGit(['config', 'user.name', 'EnergyTrace Test'], { cwd: repoDir });
  fs.writeFileSync(path.join(repoDir, 'README.md'), 'base\n');
  await runGit(['add', 'README.md'], { cwd: repoDir });
  await runGit(['commit', '-m', 'init'], { cwd: repoDir });

  const cwds = {};
  const { request } = await setup(t, async ({ step, cwd }) => {
    cwds[step.lane] = cwd;
    if (step.lane === 'dirty-lane') {
      fs.writeFileSync(path.join(cwd, 'lane_output.txt'), 'uncommitted change\n');
    }
    return `ok-${step.lane}`;
  });
  const proj = (await request('/api/projects', 'POST', { name: 'GitRepo', directory: repoDir, description: 'git' })).data;
  const created = await request('/api/jobs', 'POST', {
    projectId: proj.id, goal: 'parallel-worktrees', allowWrite: true, useWorktree: true,
    steps: [
      { roleId: 'implementation', provider: 'codex', stage: 0, lane: 'clean-lane' },
      { roleId: 'implementation', provider: 'codex', stage: 0, lane: 'dirty-lane' },
      { roleId: 'review', provider: 'codex', stage: 1, lane: 'audit' },
    ],
  });
  assert.equal(created.status, 201);
  const done = await waitJob(request, created.data.id, ['completed']);
  assert.notEqual(cwds['clean-lane'], cwds['dirty-lane']);
  assert.notEqual(cwds['clean-lane'], fs.realpathSync(repoDir));
  assert.equal(cwds.audit, fs.realpathSync(repoDir)); // read-only review does NOT create a worktree
  assert.equal(done.worktrees.length, 2);
  // Main repository MUST remain 100% untouched!
  assert.equal(await runGit(['status', '--porcelain'], { cwd: repoDir }), '');

  // Conservative cleanup removes clean-lane worktree, preserves dirty-lane worktree & branches!
  const cleaned = await request(`/api/jobs/${done.id}/cleanup-worktrees`, 'POST', {});
  assert.equal(cleaned.status, 200);
  const byStatus = Object.fromEntries(cleaned.data.results.map(r => [r.branch.includes('clean-lane') ? 'clean' : 'dirty', r.status]));
  assert.equal(byStatus.clean, 'cleaned');
  assert.equal(byStatus.dirty, 'kept_dirty');
  assert.equal(fs.existsSync(cwds['clean-lane']), false);
  assert.equal(fs.existsSync(cwds['dirty-lane']), true);

  // Clean up dirty temp worktree before temp repo deletion
  await runGit(['worktree', 'remove', '--force', cwds['dirty-lane']], { cwd: repoDir });
});

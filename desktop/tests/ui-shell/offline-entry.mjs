import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {createServer as createSocket} from 'node:net';
import {createWriteStream} from 'node:fs';
import {mkdtemp, readFile, stat, writeFile} from 'node:fs/promises';
import {extname, resolve, sep} from 'node:path';
import {createInterface} from 'node:readline';
import {webkit} from 'playwright';

const [appArgument, evidenceArgument] = process.argv.slice(2);
assert.ok(appArgument && evidenceArgument, 'Usage: node tests/ui-shell/offline-entry.mjs APP EVIDENCE_DIRECTORY');
const app = resolve(appArgument);
const evidence = resolve(evidenceArgument);
const fixture = await mkdtemp(resolve(evidence, 'offline-entry-'));
const resources = {schema: 'serafima.offline-entry/1', app, fixture, status: 'running', processes: [], calls: [], checks: {}};
const persist = () => writeFile(resolve(fixture, 'resources.json'), JSON.stringify(resources, null, 2) + '\n');
await persist();

const manifest = JSON.parse(await readFile(resolve(app, 'Contents/Resources/product-manifest.json'), 'utf8'));
const profile = JSON.parse(await readFile(resolve(app, 'Contents/Resources/payload/client.json'), 'utf8'));
const rootSurface = profile.windows.find(window => window.window_id === 'main')?.root_surface;
assert.equal(rootSurface?.owner.source, 'client');
assert.ok(profile.client_instances.every(instance => Object.keys(instance.bindings).length === 0));
const draftContext = {owner: rootSurface.owner, binding: null, catalog_token: null};
const draftKey = {surface: {kind: 'surface', local_id: rootSurface.local_id}, context_contract: 'ui.empty.v1', scope_key: 'assistant:offline-fixture'};
const draftValue = {text: 'Изолированный черновик без сети'};
const token = resolve(fixture, 'token');
await writeFile(token, 'isolated-offline-fixture\n', {mode: 0o600});
const socket = createSocket();
await new Promise(done => socket.listen(0, '127.0.0.1', done));
const port = socket.address().port;
await new Promise(done => socket.close(done));
const config = resolve(fixture, 'config.json');
await writeFile(config, JSON.stringify({server_id: 'isolated-offline-fixture', url: `wss://127.0.0.1:${port}/ui/v1/ws`, fingerprint: '0'.repeat(64), token_file: token, data_dir: resolve(fixture, 'data'), product_profile_id: manifest.identity.profile_id}) + '\n');

function nativeProbe(phase) {
  const command = [resolve(app, 'Contents/MacOS/serafima-remote'), '--probe-ui', '--remote-config', config];
  const child = spawn(command[0], command.slice(1), {stdio: ['pipe', 'pipe', 'pipe']});
  const record = {phase, pid: child.pid, command, state: 'running'};
  resources.processes.push(record);
  const stderr = createWriteStream(resolve(fixture, `${phase}.stderr`));
  child.stderr.pipe(stderr);
  const pending = new Map();
  let sequence = 0;
  let page = null;
  const lines = createInterface({input: child.stdout});
  lines.on('line', line => {
    const value = JSON.parse(line);
    if (value.type === 'event') {
      if (page && !page.isClosed()) void page.evaluate(({stream, value}) => globalThis.__offlineEvent?.(stream, value), value).catch(() => {});
      return;
    }
    const request = pending.get(value.id);
    if (!request) return;
    pending.delete(value.id);
    clearTimeout(request.timeout);
    if (value.ok) request.resolve(value.result);
    else request.reject(value.error);
  });
  child.on('exit', (code, signal) => {
    Object.assign(record, {state: 'exited', code, signal});
    for (const request of pending.values()) { clearTimeout(request.timeout); request.reject(new Error(`Native exited: ${code}/${signal}`)); }
    pending.clear();
  });
  const exit = new Promise((done, reject) => { child.once('close', done); child.once('error', reject); });
  return {
    attach: value => { page = value; },
    call: (op, args = {}, origin = phase) => {
      resources.calls.push({origin, op, args});
      return new Promise((resolve, reject) => {
        const id = `${phase}-${++sequence}`;
        const timeout = setTimeout(() => { pending.delete(id); reject(new Error(`Native timeout: ${op}`)); }, 10_000);
        pending.set(id, {resolve, reject, timeout});
        child.stdin.write(JSON.stringify({id, op, args}) + '\n');
      });
    },
    close: async () => {
      page = null;
      child.stdin.end();
      const kill = setTimeout(() => child.kill('SIGTERM'), 5000);
      try { await exit; } finally { clearTimeout(kill); lines.close(); stderr.end(); }
      assert.equal(record.code, 0, `Native ${phase} did not stop cleanly`);
    },
  };
}

const dist = resolve(app, 'Contents/Resources/payload/dist');
const mime = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.woff2': 'font/woff2'};
const server = createServer(async (request, response) => {
  try {
    const path = resolve(dist, '.' + decodeURIComponent(new URL(request.url, 'http://localhost').pathname));
    if (!path.startsWith(dist + sep) || !(await stat(path)).isFile()) throw new Error('not found');
    response.setHeader('content-type', mime[extname(path)] ?? 'application/octet-stream');
    response.end(await readFile(path));
  } catch { response.writeHead(404).end(); }
});
const nativeArgs = args => Object.fromEntries(Object.entries(args).map(([key, value]) => [key.replace(/[A-Z]/g, letter => '_' + letter.toLowerCase()), value]));
let probe;
let browser;
let serving = false;
try {
  probe = nativeProbe('seed');
  await assert.rejects(probe.call('ui_catalog_get'), error => error.code === 'disconnected' && /Connection refused/.test(error.message));
  await probe.call('ui_draft_save', {ctx: draftContext, key: draftKey, value: draftValue, draft_schema_version: '1'});
  const submitted = await probe.call('ui_text_submit', {conversation_id: 'offline-fixture', text: 'Сообщение в локальной очереди', mode: 'queued', target_turn_id: null});
  await probe.close();
  probe = nativeProbe('cold');
  const snapshot = await probe.call('ui_text_snapshot');
  assert.equal(snapshot.connected, false);
  assert.equal(snapshot.hello, null);
  assert.equal(snapshot.commands.length, 1);
  assert.equal(snapshot.commands[0].local_id, submitted.local_id);
  assert.equal(snapshot.commands[0].state, 'pending');
  assert.deepEqual((await probe.call('ui_draft_read', {ctx: draftContext, key: draftKey})).value, draftValue);
  resources.checks.real_connection_refused = true;
  resources.checks.cold_native_queue_and_draft = true;
  await new Promise(done => server.listen(0, '127.0.0.1', done));
  serving = true;
  const origin = `http://127.0.0.1:${server.address().port}`;
  browser = await webkit.launch({headless: true});
  const context = await browser.newContext({locale: 'ru-RU', viewport: {width: 420, height: 640}});
  const externalRequests = [];
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === origin || ['data:', 'blob:', 'about:'].includes(url.protocol)) await route.continue();
    else { externalRequests.push(url.href); await route.abort(); }
  });
  const open = async (wrongIdentity = false) => {
    const page = await context.newPage();
    page.setDefaultTimeout(10_000);
    probe.attach(page);
    await page.exposeFunction('__offlineInvoke', async (op, args) => {
      const value = await probe.call(op, nativeArgs(args), wrongIdentity ? 'foreign-ui' : 'local-ui');
      return wrongIdentity && op === 'ui_product_info' ? {...value, application_id: 'org.foreign.fixture'} : value;
    });
    await page.addInitScript(() => {
      const listeners = new Map();
      globalThis.__offlineEvent = (stream, value) => { for (const handler of listeners.get(stream) ?? []) handler({payload: value}); };
      globalThis.__TAURI__ = {
        core: {invoke: (op, args = {}) => globalThis.__offlineInvoke(op, args)},
        event: {listen: async (stream, handler) => {
          const list = listeners.get(stream) ?? [];
          listeners.set(stream, [...list, handler]);
          if (stream === 'ui://text-event') await globalThis.__offlineInvoke('ui_text_subscribe', {});
          return () => listeners.set(stream, (listeners.get(stream) ?? []).filter(item => item !== handler));
        }},
      };
    });
    await page.goto(`${origin}/distribution.html`);
    return page;
  };
  const page = await open();
  await page.getByTestId('assistant-panel').waitFor();
  await page.getByTestId('assistant-offline-queue').filter({hasText: 'Сохранено сообщений: 1.'}).waitFor();
  assert.equal(await page.getByTestId('assistant-connection').textContent(), 'Нет связи');
  assert.equal(await page.getByTestId('ui-unavailable').count(), 0);
  assert.ok(await page.getByTestId('assistant-input').isDisabled());
  assert.ok(!resources.calls.some(call => call.origin === 'local-ui' && call.op === 'ui_catalog_get'));
  assert.ok(resources.calls.some(call => call.origin === 'local-ui' && call.op === 'ui_text_snapshot'));
  resources.checks.actual_dist_local_boot_without_catalog = true;
  await page.close();
  const foreign = await open(true);
  await foreign.getByTestId('ui-identity-mismatch').waitFor();
  assert.equal(await foreign.getByTestId('assistant-panel').count(), 0);
  assert.deepEqual(resources.calls.filter(call => call.origin === 'foreign-ui').map(call => call.op), ['ui_product_info']);
  resources.checks.foreign_identity_rejected_before_mount = true;
  assert.deepEqual(externalRequests, []);
  resources.checks.no_external_requests = true;
  await foreign.close();
  assert.deepEqual((await probe.call('ui_draft_read', {ctx: draftContext, key: draftKey})).value, draftValue);
  assert.equal((await probe.call('ui_text_snapshot')).commands.length, 1);
  resources.identity = manifest.identity;
  resources.status = 'pass';
} catch (error) {
  resources.status = 'fail';
  resources.error = error instanceof Error ? error.stack : error;
  process.exitCode = 1;
} finally {
  await browser?.close();
  await probe?.close();
  if (serving) await new Promise(done => server.close(done));
  await persist();
  console.log(JSON.stringify({status: resources.status, fixture, checks: resources.checks, error: resources.error}));
}

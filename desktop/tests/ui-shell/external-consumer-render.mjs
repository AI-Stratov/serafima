import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {cp, mkdir, readdir, readFile, realpath, writeFile} from 'node:fs/promises';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {build, preview} from 'vite';
import vue from '@vitejs/plugin-vue';
import {webkit} from 'playwright';
import {tokens} from '../../front/tokens.js';
import {runtime} from './developer-native.mjs';

const desktop = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const [consumerArg, installedArg, stateArg, evidenceArg, python] = process.argv.slice(2);
assert(consumerArg && installedArg && stateArg && evidenceArg && python, 'Не заданы пути external consumer');
const consumer = await realpath(resolve(consumerArg));
const installed = await realpath(resolve(installedArg));
const state = resolve(stateArg);
const evidence = resolve(evidenceArg);
const product = resolve(desktop, '../product');
const sdk = join(consumer, 'node_modules/@serafima/ui-sdk/dist/index.js');
const external = join(consumer, 'node_modules/@serafima/serafima-external-consumer-ui/dist/index.js');
const assistant = join(consumer, 'node_modules/@serafima/assistant-ui/dist/index.js');
const cabinet = join(consumer, 'node_modules/@serafima/cabinet-ui/dist/index.js');
const contracts = join(consumer, 'node_modules/@serafima/conversation-ui-contracts/dist/index.js');
const workspace = join(consumer, 'node_modules/@serafima/workspace-ui/dist/index.js');
const profileFile = resolve(process.env.SERAFIMA_EXTERNAL_CLIENT_PROFILE ?? join(product, 'distribution/remote/client.json'));
const profileBytes = await readFile(profileFile);
const selectedProfile = JSON.parse(profileBytes.toString('utf8'));
assert(selectedProfile.client_instances.some(instance => instance.module_id === 'cabinet-ui'), 'Выбранный product profile не содержит cabinet-ui');
assert.deepEqual(selectedProfile.client_instances.map(row => row.module_id).sort(), ['assistant-ui', 'cabinet-ui', 'workspace-ui']);
const report = {status: 'failed', checks: [], errors: [], scope: 'packed external plugin; real installed wheel Host/catalog/TLS gateway; standard Shell boot; headless native adapter'};
report.nativeTextFixture = 'actual product Native/Host with issued directory; installed window is outside this gate';
report.externalRequests = [];
await mkdir(evidence, {recursive: true});
await writeFile(join(evidence, 'selected-client-profile.json'), profileBytes);
report.selectedProfile = {path: profileFile, sha256: createHash('sha256').update(profileBytes).digest('hex')};
let nativeRuntime;
let server;
let browser;
let page;
const rpc = (method, args = {}) => nativeRuntime.rpc(method, args);

async function request(method, args = {}) {
  const response = await rpc(method, args);
  assert(response.ok, JSON.stringify(response));
  return response.result;
}

async function poll(check, description) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    if (await check()) return;
    await new Promise(resolvePoll => setTimeout(resolvePoll, 25));
  }
  throw new Error(`external consumer state timeout: ${description}`);
}

async function files(directory, prefix = '') {
  const result = [];
  for (const entry of await readdir(directory, {withFileTypes: true})) {
    const path = join(prefix, entry.name);
    if (entry.isDirectory()) result.push(...await files(join(directory, entry.name), path));
    else result.push(path);
  }
  return result;
}

async function openCapabilities(target) {
  await target.locator('[data-testid="workspace"], [data-testid="assistant-panel"]').first().waitFor();
  await target.getByRole('button', {name: 'Кабинет', exact: true}).click();
  await target.getByTestId('cabinet-tab-capabilities').click();
}

const shell = path => JSON.stringify(join(desktop, 'front/src/shell', path));
await writeFile(join(consumer, 'index.html'), '<!doctype html><html><body><div id="app"></div><script type="module" src="/entry.ts"></script></body></html>');
await writeFile(join(consumer, 'entry.ts'), `
import ${shell('appearance.ts')};
import ${JSON.stringify(join(consumer, 'node_modules/@serafima/assistant-ui/dist/assistant-ui.css'))};
import ${JSON.stringify(join(consumer, 'node_modules/@serafima/cabinet-ui/dist/cabinet-ui.css'))};
import ${JSON.stringify(join(consumer, 'node_modules/@serafima/workspace-ui/dist/workspace-ui.css'))};
import {createApp} from 'vue';
import Shell from ${shell('Shell.vue')};
import {parseClientProfile} from ${shell('registry.ts')};
import {events, retained} from '@serafima/serafima-external-consumer-ui';
const handlers = new Map();
const replies = [];
window.__developerEvent=(event,payload)=>{for(const handler of handlers.get(event)??[])handler({payload});};
let holdSettings = false;
let settingsHeld = false;
let releaseSettings;
window.__TAURI__ = {core:{invoke:async(command,args={})=>{
 const reply=await window.externalNative(command,args);
 if(holdSettings && command==='ui_query' && args.queryId==='settings') {
  holdSettings=false;settingsHeld=true;await new Promise(resolve=>{releaseSettings=resolve;});
 }
 replies.push({command,args,reply});
 if(!reply.ok) throw reply.error;
 return reply.result;
}},event:{listen:async(event,handler)=>{const group=handlers.get(event)??new Set();group.add(handler);handlers.set(event,group);return()=>group.delete(handler);}}};
let app;
function mount(enabled=true,staticRoot=false) {
 const source=structuredClone(${JSON.stringify(selectedProfile)});
 if(staticRoot)source.windows[0].root_surface={owner:{source:'client',instance_id:'assistant_a'},kind:'surface',local_id:'assistant_panel'};
 source.roles=source.roles.filter(role=>role.role!=='cabinet_extensions');
 source.roles.push({role:'cabinet_extensions',providers:enabled?[{source:'backend',endpoint:'primary',instance_id:'external'}]:[]});
 const profile=parseClientProfile(source);
 app=createApp(Shell,{profile});
 app.config.errorHandler=error=>{window.externalError=String(error);};
 app.mount('#app');
}
window.externalHarness={events,replies,mount,holdSettings:()=>{holdSettings=true;},settingsHeld:()=>settingsHeld,releaseSettings:()=>releaseSettings(),unmount:()=>app.unmount(),retained:()=>Promise.all(retained.map(async call=>{try{await call();return 'accepted';}catch(error){return error.code??String(error);}})),open:local_id=>{for(const handler of handlers.get('ui://open-surface')??[])handler({payload:{surface:{owner:{source:'backend',server_id:replies.find(row=>row.command==='ui_catalog_get')?.reply.result.server_id,instance_id:'external'},kind:'surface',local_id},context:{}}});}};
try{mount();}catch(error){window.externalError=String(error);}
`);

try {
  nativeRuntime = await runtime({desktop,product,consumer,installed,state,evidence,python,profile:profileFile,report});
  nativeRuntime.onEvent=frame=>{if(frame.stream==='ui://text-event'&&page&&!page.isClosed())void page.evaluate(value=>window.__developerEvent('ui://text-event',value),frame.value).catch(()=>{});};
  const aliases = {'@serafima/ui-sdk': sdk, '@serafima/serafima-external-consumer-ui': external, '@serafima/assistant-ui/text':join(consumer,'node_modules/@serafima/assistant-ui/dist/text.js'),'@serafima/assistant-ui': assistant, '@serafima/cabinet-ui': cabinet,'@serafima/workspace-ui':workspace, '@serafima/conversation-ui-contracts': contracts, vue: join(desktop, 'node_modules/vue/dist/vue.runtime.esm-bundler.js')};
  const generatedRegistry = join(consumer, 'registry.generated.ts');
  execFileSync(process.execPath, [join(desktop, 'scripts/build-ui-registry.mjs'), '--profile', profileFile, '--sources', [assistant, cabinet, workspace, external].join(','), '--out', generatedRegistry]);
  report.registrySha256 = createHash('sha256').update(await readFile(generatedRegistry)).digest('hex');
  const registry = {
    name: 'external-consumer-registry',
    enforce: 'pre',
    resolveId(id, importer) {if (id === './registry.generated' && importer?.endsWith('/front/src/shell/boot.ts')) return '\0external-consumer-registry';},
    load(id) {if (id === '\0external-consumer-registry') return `import external from ${JSON.stringify(external)};import * as generated from ${JSON.stringify(generatedRegistry)};export const GENERATED_MODULES=generated.GENERATED_MODULES.map(item=>new URLSearchParams(location.search).has('bad-api')&&item.module_id===external.module_id?{...item,ui_api:'99'}:item);export const GENERATED_NATIVE_REQUIREMENTS=generated.GENERATED_NATIVE_REQUIREMENTS;`;},
  };
  await build({root: consumer, configFile: false, publicDir:join(desktop,'ui'), plugins: [vue(), tokens(join(desktop, 'front/src/ds/tokens.json')), registry], resolve: {alias: Object.entries(aliases).map(([find,replacement])=>({find:new RegExp('^'+find.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+'$'),replacement}))}, build: {outDir: join(consumer, 'dist'), emptyOutDir: true}, logLevel: 'warn'});
  await cp(join(consumer, 'dist'), join(evidence, 'compiled-entry'), {recursive: true});
  await cp(join(consumer, 'entry.ts'), join(evidence, 'compiled-entry-source.ts'));
  const distFiles = await files(join(consumer, 'dist'));
  report.entry = Object.fromEntries(await Promise.all(distFiles.map(async path => [path, createHash('sha256').update(await readFile(join(consumer, 'dist', path))).digest('hex')])));
  server = await preview({root: consumer, configFile: false, preview: {host: '127.0.0.1', port: 0}, build: {outDir: join(consumer, 'dist')}});
  const address = server.httpServer.address();
  const url = `http://127.0.0.1:${address.port}/`;
  browser = await webkit.launch({headless: true});
  page = await browser.newPage({viewport: {width: 800, height: 640}});
  page.setDefaultTimeout(15000);
  page.on('pageerror', error => report.errors.push(error.message));
  await page.exposeFunction('externalNative', (method, args) => rpc(method, args));
  await page.route('**/*', route => {
    if (new URL(route.request().url()).hostname === '127.0.0.1') return route.continue();
    report.externalRequests.push(route.request().url());
    return route.abort();
  });
  await page.goto(url);
  await openCapabilities(page);
  await page.getByText('Внешний плагин в слоте', {exact: true}).waitFor();
  assert.equal(await page.evaluate(() => window.externalError), undefined);
  report.checks.push('current Workspace root navigates to actual packed Cabinet and external slot from installed wheel catalog');
  await page.getByRole('button', {name: 'Открыть внешний плагин', exact: true}).click();
  await page.getByRole('button', {name: 'Настройки внешнего плагина', exact: true}).waitFor();
  await page.getByText('Эта справка загружена из установленного wheel независимого плагина.', {exact: false}).waitFor();
  await page.getByRole('button', {name: 'Проверить ошибку', exact: true}).click();
  await page.getByRole('alert').filter({hasText: 'Контрольная ошибка внешнего плагина'}).waitFor();
  report.checks.push('real backend fault is shown and does not remove navigation');
  await page.evaluate(() => window.externalHarness.holdSettings());
  await page.getByRole('button', {name: 'Настройки внешнего плагина', exact: true}).click();
  await page.waitForFunction(() => window.externalHarness.settingsHeld());
  const disabledWhileLoading = await page.locator('select').isDisabled();
  if (!disabledWhileLoading) await page.locator('select').selectOption('second');
  await page.screenshot({path: join(evidence, 'held-read-before.png')});
  await page.evaluate(() => window.externalHarness.releaseSettings());
  await page.waitForFunction(() => window.externalHarness.replies.some(row => row.command === 'ui_query' && row.args.queryId === 'settings' && row.reply.ok));
  await page.evaluate(() => new Promise(resolveFrame => requestAnimationFrame(() => requestAnimationFrame(resolveFrame))));
  const valueAfterRead = await page.locator('select').inputValue();
  report.heldRead = {disabledWhileLoading, selectedWhileLoading: disabledWhileLoading ? null : 'second', valueAfterRead};
  await page.screenshot({path: join(evidence, 'held-read-after.png')});
  if (!disabledWhileLoading) assert.equal(valueAfterRead, 'second', 'late initial query overwrote a user edit');
  report.checks.push('held initial settings read cannot overwrite an enabled user edit');
  await poll(async () => !await page.locator('select').isDisabled(), 'settings form ready');
  await page.locator('select').selectOption('second');
  await page.getByRole('button', {name: 'Сохранить внешнюю настройку', exact: true}).click();
  const ctx = await page.evaluate(()=>window.externalHarness.replies.find(row=>row.command==='ui_query'&&row.args.queryId==='settings'&&row.args.ctx.owner.source==='backend'&&row.args.ctx.owner.instance_id==='external').args.ctx);
  assert.equal(ctx.owner.instance_id,'external');
  await poll(async () => {const reply=await rpc('ui_query',{ctx,queryId:'settings',input:{}});return reply.ok&&reply.result.value==='second'&&reply.result.resource_revision==='s2';}, 'settings second/s2');
  const conflict = await rpc('ui_command', {ctx, commandId: 'set_value', input: {value: 'third'}, expectedResourceRevision: 's1'});
  assert.equal(conflict.ok, true); assert.equal(conflict.result.status,'blocked'); assert.match(conflict.result.error,/^stale_revision:/);
  report.checks.push('public settings form writes actual revisioned setting; stale revision is rejected');
  await page.screenshot({path: join(evidence, 'settings.png')});
  await page.evaluate(() => window.externalHarness.unmount());
  await page.waitForFunction(() => window.externalHarness.events.includes('instance-dispose'));
  const callsBefore = (await request('report')).calls.length;
  const disposedCalls = await page.evaluate(() => window.externalHarness.retained());
  assert(disposedCalls.length > 0 && disposedCalls.every(code => code === 'scope_disposed'), JSON.stringify(disposedCalls));
  assert.equal((await request('report')).calls.length, callsBefore);
  const events = await page.evaluate(() => [...window.externalHarness.events]);
  assert.equal(events.filter(x => x === 'instance-dispose').length, 1);
  assert(events.includes('instance-abort') && events.includes('instance-scope-dispose') && events.includes('extension-abort') && events.includes('extension-dispose'));
  report.lifecycle = {events, disposedCalls, noPostDisposeWireCalls: true};
  await request('restart');
  await page.reload();
  await openCapabilities(page);
  await page.getByRole('button', {name: 'Открыть внешний плагин', exact: true}).click();
  await page.getByRole('button', {name: 'Настройки внешнего плагина', exact: true}).click();
  await page.waitForFunction(() => document.querySelector('select')?.value === 'second');
  report.checks.push('installed wheel state survives real Host/gateway restart');
  await page.evaluate(() => window.externalHarness.unmount());
  const absent = await request('restart', {enabled: false});
  assert(!absent.instance_ids.includes('external'));
  assert(absent.instance_ids.includes('workspace'));
  await page.evaluate(() => window.externalHarness.mount(false));
  await openCapabilities(page);
  assert.equal(await page.locator('.external-extension').count(), 0);
  report.checks.push('removing external backend and profile provider removes the packed plugin from composition');
  report.pythonApiNegative = await request('incompatible');
  assert.match(report.pythonApiNegative.message, /api_version|API|api/i);
  await page.evaluate(() => window.externalHarness.unmount());
  await page.evaluate(() => window.externalHarness.mount(true));
  await openCapabilities(page);
  await page.getByRole('button', {name: 'Открыть внешний плагин', exact: true}).waitFor();
  report.checks.push('external module re-adds after removal and incompatible Python API is rejected');
  const negative = await browser.newPage();
  await negative.exposeFunction('externalNative', (method, args) => rpc(method, args));
  await negative.goto(`${url}?bad-api=1`);
  await negative.waitForFunction(() => Boolean(window.externalError) || Boolean(document.querySelector('[data-testid="ui-unavailable"]')) || Boolean(document.querySelector('[data-testid="workspace"]')));
  if (!await negative.evaluate(() => Boolean(window.externalError)||Boolean(document.querySelector('[data-testid="ui-unavailable"]')))) await openCapabilities(negative);
  await negative.waitForFunction(() => Boolean(window.externalError) || Boolean(document.querySelector('[data-testid="ui-unavailable"]')) || Boolean(document.querySelector('.external-extension')));
  report.uiApiNegative = await negative.evaluate(() => window.externalError ?? document.querySelector('[data-testid="ui-unavailable"]')?.textContent);
  await negative.screenshot({path: join(evidence, 'incompatible-ui.png')});
  await writeFile(join(evidence, 'incompatible-ui.html'), await negative.content());
  assert.match(report.uiApiNegative, /ui_api|API|api/i);
  await negative.close();
  report.checks.push('normal Shell entry rejects an incompatible UI API instead of mounting it');
  assert.deepEqual(report.errors, []);
  assert.deepEqual(report.externalRequests, []);
  const backendReport = await request('report');
  assert.equal(backendReport.model_called, false);
  assert.deepEqual(backendReport.submits, []);
  await writeFile(join(evidence, 'backend.json'), `${JSON.stringify(backendReport, null, 2)}\n`);
  report.status = 'passed';
} catch (error) {
  report.error = String(error?.stack ?? error);
  if (page) {await page.screenshot({path: join(evidence, 'failure.png')}).catch(() => {}); await writeFile(join(evidence, 'failure.html'), await page.content()).catch(() => {});}
  process.exitCode = 1;
} finally {
  report.calls = nativeRuntime?.calls ?? [];
  if (nativeRuntime) {try {await writeFile(join(evidence, 'backend-final.json'), JSON.stringify(await request('report'), null, 2) + '\n');} catch {}}
  await browser?.close();
  await server?.close();
  try {await nativeRuntime?.close();} catch(error){report.cleanupError=String(error);report.status='failed';process.exitCode=1;}
  await writeFile(join(evidence, 'report.json'), `${JSON.stringify(report, null, 2)}\n`);
  console.log(`external-consumer ${report.status}: ${evidence}`);
}

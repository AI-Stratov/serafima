import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {cp, mkdir, readFile, realpath, writeFile} from 'node:fs/promises';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {build, preview} from 'vite';
import vue from '@vitejs/plugin-vue';
import {webkit} from 'playwright';
import {tokens} from '../../front/tokens.js';
import {runtime} from './developer-native.mjs';

const desktop = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const [consumerArg, installedArg, stateArg, evidenceArg, python] = process.argv.slice(2);
assert(consumerArg && installedArg && stateArg && evidenceArg && python);
const consumer = await realpath(resolve(consumerArg));
const installed = await realpath(resolve(installedArg));
const evidence = resolve(evidenceArg);
const product = resolve(desktop, '../product');
const profileFile = resolve(process.env.SERAFIMA_EXTERNAL_CLIENT_PROFILE ?? join(product, 'distribution/remote/client.json'));
const profileBytes = await readFile(profileFile);
const selectedProfile = JSON.parse(profileBytes.toString('utf8'));
let generatedProfile = selectedProfile;
try {generatedProfile = JSON.parse(await readFile(join(evidence, 'generated-client-profile.json'), 'utf8'));}
catch (error) {if (error.code !== 'ENOENT') throw error;}
assert.deepEqual(selectedProfile.client_instances.map(row => row.module_id).sort(), ['assistant-ui', 'cabinet-ui', 'workspace-ui']);
assert.deepEqual(selectedProfile.windows[0].root_surface, {owner: {source: 'client', instance_id: 'workspace_a'}, kind: 'surface', local_id: 'workspace'});
assert.deepEqual(generatedProfile.client_instances, selectedProfile.client_instances);
assert.deepEqual(generatedProfile.windows, selectedProfile.windows);
const report = {status: 'failed', checks: [], errors: [], externalRequests: [], processes: [], scope: 'unchanged generated wheel/tgz; actual Host TLS and product Native; compiled Shell/custom four-module profile; no installed GUI or model task'};
report.fonts = [];
report.layouts = [];
report.selectedProfile = {path: profileFile, sha256: createHash('sha256').update(profileBytes).digest('hex')};
await mkdir(evidence, {recursive: true});
await writeFile(join(evidence, 'selected-client-profile.json'), profileBytes);
const pkg = name => join(consumer, 'node_modules/@serafima', name);
const sdk = join(pkg('ui-sdk'), 'dist/index.js');
const module = join(pkg('serafima-external-consumer-ui'), 'dist/index.js');
const shell = name => JSON.stringify(join(desktop, 'front/src/shell', name));
await writeFile(join(consumer, 'index.html'), '<!doctype html><html><body><div id="app"></div><script type="module" src="/entry.ts"></script></body></html>');
await writeFile(join(consumer, 'entry.ts'), `
import ${shell('appearance.ts')};
import ${JSON.stringify(join(pkg('assistant-ui'), 'dist/assistant-ui.css'))};
import ${JSON.stringify(join(pkg('cabinet-ui'), 'dist/cabinet-ui.css'))};
import ${JSON.stringify(join(pkg('workspace-ui'), 'dist/workspace-ui.css'))};
import {createApp} from 'vue';
import Shell from ${shell('Shell.vue')};
import {parseClientProfile} from ${shell('registry.ts')};
const handlers = new Map();
const replies = [];
let badQuery = false;
let holdQuery = false;
let held = false;
let release;
window.__developerEvent = (event,payload) => {for(const handler of handlers.get(event)??[])handler({payload});};
window.__TAURI__ = {core:{invoke:async(command,args={})=>{
 if(command==='ui_open_surface') {window.__developerEvent('ui://open-surface',args);return null;}
 const input = badQuery && command==='ui_query' && args.queryId==='progress' ? {...args,input:{extra:1}} : args;
 if(input!==args) badQuery=false;
 const reply=await window.developerNative(command,input);
 replies.push({command,args:input,reply});
 if(holdQuery && command==='ui_query' && args.queryId==='progress') {holdQuery=false;held=true;await new Promise(done=>{release=done;});}
 if(!reply.ok) throw reply.error;
 return reply.result;
}},event:{listen:async(event,handler)=>{const group=handlers.get(event)??new Set();group.add(handler);handlers.set(event,group);return()=>group.delete(handler);}}};
let app;
function mount({enabled=true,slot=true,staticRoot=false}={}) {
 const source=structuredClone(${JSON.stringify(generatedProfile)});
 if(staticRoot) source.windows[0].root_surface={owner:{source:'client',instance_id:'assistant_a'},kind:'surface',local_id:'assistant_panel'};
 source.roles=source.roles.filter(role=>role.role!=='cabinet_extensions');
 if(slot) source.roles.push({role:'cabinet_extensions',providers:enabled?[{source:'backend',endpoint:'primary',instance_id:'external'}]:[]});
 const navigation=source.roles.find(role=>role.role==='navigation');
 navigation.providers=navigation.providers.filter(provider=>provider.instance_id!=='external');
 if(enabled) navigation.providers.push({source:'backend',endpoint:'primary',instance_id:'external'});
 app=createApp(Shell,{profile:parseClientProfile(source)});
 app.config.errorHandler=error=>{window.templateError=String(error);};
 app.mount('#app');
}
window.templateHarness={replies,mount,unmount:()=>app.unmount(),badQuery:()=>{badQuery=true;},holdQuery:()=>{holdQuery=true;held=false;},held:()=>held,release:()=>release()};
try{mount();}catch(error){window.templateError=String(error);}
`);
let backend;
let server;
let browser;
let page;
async function until(read, accept, label) {
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {const value = await read(); if (accept(value)) return value; await new Promise(done => setTimeout(done, 30));}
  throw new Error(label);
}
const rpc = (command, args = {}) => backend.rpc(command, args);
async function connectPage(url, expectFailure = false) {
  const current = await browser.newPage({viewport: {width: 760, height: 640}});
  current.setDefaultTimeout(15_000);
  current.on('pageerror', error => report.errors.push(error.message));
  current.on('response', response => {if (new URL(response.url()).pathname.endsWith('.woff2')) report.fonts.push({url: response.url(), status: response.status()});});
  await current.exposeFunction('developerNative', rpc);
  await current.route('**/*', route => {
    if (new URL(route.request().url()).origin === new URL(url).origin) return route.continue();
    report.externalRequests.push(route.request().url());
    return route.abort();
  });
  await current.goto(url);
  await current.waitForFunction(() => window.templateError || document.querySelector('[data-testid="workspace"]') || document.querySelector('[data-testid="ui-unavailable"]'));
  if (!expectFailure) assert.equal(await current.evaluate(() => window.templateError), undefined);
  return current;
}
async function openCabinet() {
  await page.getByRole('button', {name: 'Кабинет', exact: true}).click();
  await page.getByTestId('cabinet-tab-capabilities').click();
}
async function openRoute() {
  await page.getByTestId('ui-navigation-progress_surface').click();
  await page.locator('.progress-panel li').first().waitFor();
}
try {
  backend = await runtime({desktop, product, consumer, installed, state: resolve(stateArg), evidence, python, profile: profileFile, report});
  const aliases = [
    ['@serafima/assistant-ui/text', join(pkg('assistant-ui'), 'dist/text.js')],
    ['@serafima/assistant-ui', join(pkg('assistant-ui'), 'dist/index.js')],
    ['@serafima/conversation-ui-contracts', join(pkg('conversation-ui-contracts'), 'dist/index.js')],
    ['@serafima/cabinet-ui', join(pkg('cabinet-ui'), 'dist/index.js')],
    ['@serafima/workspace-ui', join(pkg('workspace-ui'), 'dist/index.js')],
    ['@serafima/ui-sdk', sdk],
    ['vue', join(desktop, 'node_modules/vue/dist/vue.runtime.esm-bundler.js')],
  ].map(([name, replacement]) => ({find: new RegExp('^' + name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '$'), replacement}));
  const generatedRegistry = join(consumer, 'registry.generated.ts');
  execFileSync(process.execPath, [join(desktop, 'scripts/build-ui-registry.mjs'), '--profile', profileFile, '--sources', [join(pkg('assistant-ui'), 'dist/index.js'), join(pkg('cabinet-ui'), 'dist/index.js'), join(pkg('workspace-ui'), 'dist/index.js'), module].join(','), '--out', generatedRegistry]);
  report.registrySha256 = createHash('sha256').update(await readFile(generatedRegistry)).digest('hex');
  const registry = {
    name: 'generated-consumer-registry', enforce: 'pre',
    resolveId(id, importer) {if (id === './registry.generated' && importer?.endsWith('/front/src/shell/boot.ts')) return '\0generated-consumer';},
    load(id) {if (id === '\0generated-consumer') return `import external from ${JSON.stringify(module)};import * as generated from ${JSON.stringify(generatedRegistry)};export const GENERATED_MODULES=generated.GENERATED_MODULES.map(item=>new URLSearchParams(location.search).has('bad-api')&&item.module_id===external.module_id?{...item,ui_api:'99'}:item);export const GENERATED_NATIVE_REQUIREMENTS=generated.GENERATED_NATIVE_REQUIREMENTS;`;},
  };
  await build({root: consumer, configFile: false, publicDir: join(desktop, 'ui'), plugins: [vue(), tokens(join(desktop, 'front/src/ds/tokens.json')), registry], resolve: {alias: aliases}, build: {outDir: join(consumer, 'dist'), emptyOutDir: true}, logLevel: 'warn'});
  await cp(join(consumer, 'dist'), join(evidence, 'compiled-entry'), {recursive: true});
  server = await preview({root: consumer, configFile: false, preview: {host: '127.0.0.1', port: 0}, build: {outDir: join(consumer, 'dist')}});
  const url = `http://127.0.0.1:${server.httpServer.address().port}/`;
  browser = await webkit.launch({headless: true});
  page = await connectPage(url);
  backend.onEvent = frame => {if (frame.stream === 'ui://text-event' && page && !page.isClosed()) void page.evaluate(value => window.__developerEvent('ui://text-event', value), frame.value).catch(() => {});};
  await page.getByTestId('workspace-incoming').waitFor();
  const snapshot = await until(() => rpc('ui_text_snapshot'), reply => reply.ok && reply.result.connected && reply.result.conversation_provider_instance_id, 'real Native text connection not ready');
  report.nativeScope = {connected: snapshot.result.connected, provider: snapshot.result.conversation_provider_instance_id, hello: snapshot.result.hello};
  report.checks.push('normal current Workspace home and issued native provider; three existing core modules plus generated module');
  await openCabinet();
  await page.locator('.progress-section').waitFor();
  await page.getByRole('button', {name: 'Открыть пример плагина', exact: true}).click();
  await page.locator('.progress-panel li').first().waitFor();
  assert.deepEqual(await page.locator('.progress-panel li').allTextContents(), ['Чтение каталога: Готово', 'Показ раздела: В работе', 'Открыть справку: Впереди']);
  await until(() => page.evaluate(() => window.templateHarness.replies.filter(row => row.command === 'ui_docs_read')), rows => rows.some(row => row.reply.ok && row.reply.result.text.includes('пробельные символы')), 'real generated help missing');
  assert((await page.locator('.progress-panel').textContent()).includes('Учебные данные'));
  report.checks.push('unchanged generated placement, owner route, live readonly query and actual package docs');
  await page.evaluate(() => window.templateHarness.badQuery());
  await page.getByRole('button', {name: 'Обновить данные', exact: true}).click();
  await page.locator('.progress-panel [role="alert"]').waitFor();
  assert.match(await page.locator('.progress-panel [role="alert"]').textContent(), /Не удалось загрузить данные/);
  assert.equal(await page.locator('.progress-panel li').count(), 0);
  assert(await page.evaluate(() => window.templateHarness.replies.some(row => row.command === 'ui_query' && row.args.queryId === 'progress' && !row.reply.ok && row.reply.error.code === 'bad_request')));
  await page.getByRole('button', {name: 'Обновить данные', exact: true}).click();
  await page.locator('.progress-panel li').first().waitFor();
  report.checks.push('actual malformed query refusal crosses Native/SDK, safe error clears stale data and explicit refresh recovers');
  for (const [width, theme] of [[320, 'dark'], [760, 'light']]) {
    await page.setViewportSize({width, height: 640});
    const faces = await page.evaluate(async theme => {
      document.documentElement.dataset.theme = theme;
      const loaded = await document.fonts.load('14px Commissioner', 'Привет Latin');
      await document.fonts.ready;
      return loaded.map(face => ({family: face.family, status: face.status}));
    }, theme);
    const styles = await page.locator('.progress-panel button').evaluate(element => ({font: getComputedStyle(element).fontFamily, inherited: getComputedStyle(element.parentElement).fontFamily, left: element.getBoundingClientRect().left, right: element.getBoundingClientRect().right, width: innerWidth, overflow: document.documentElement.scrollWidth > innerWidth}));
    assert.equal(styles.font, styles.inherited);
    assert.match(styles.font, /Commissioner/);
    assert(faces.length >= 2 && faces.every(face => face.status === 'loaded'));
    assert(styles.left >= 0 && styles.right <= styles.width && !styles.overflow, JSON.stringify(styles));
    report.layouts.push({width, theme, ...styles, faces});
    await page.screenshot({path: join(evidence, `generated-${width}.png`)});
  }
  report.checks.push('generated controls inherit normal product font and stay within narrow/wide layouts');
  await page.evaluate(() => window.templateHarness.holdQuery());
  await page.getByRole('button', {name: 'Обновить данные', exact: true}).click();
  await page.waitForFunction(() => window.templateHarness.held());
  await openCabinet();
  await page.evaluate(() => window.templateHarness.release());
  await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
  assert.equal(await page.locator('.progress-panel').count(), 0);
  report.checks.push('late query completion after route dispose does not replace the current Cabinet');
  await page.evaluate(() => window.templateHarness.unmount());
  await rpc('restart');
  await page.reload();
  await openRoute();
  report.checks.push('same normal wheel/tgz reopen after actual Host and Native restart');
  await page.evaluate(() => {window.templateHarness.unmount(); window.templateHarness.mount({slot:false});});
  await openCabinet();
  assert.equal(await page.locator('.progress-section').count(), 0);
  await openRoute();
  report.checks.push('missing optional placement role leaves generated route/query available');
  await page.evaluate(() => {window.templateHarness.unmount(); window.templateHarness.mount({staticRoot:true});});
  await page.getByTestId('assistant-panel').waitFor();
  const draft = 'Developer draft\nline two';
  await until(() => page.getByTestId('assistant-input').isEnabled(), value => value, 'static composer not ready');
  await page.getByTestId('assistant-input').fill(draft);
  const savedDraft = await until(() => backend.calls.find(call => call.command === 'ui_draft_save' && call.args.value?.text === draft), Boolean, 'real Native draft not saved');
  assert.equal(savedDraft.args.key.owner.instance_id, 'assistant_a');
  assert.equal(savedDraft.args.key.surface.owner.instance_id, 'assistant_a');
  report.preservedStaticDraftKey = savedDraft.args.key;
  await openRoute();
  report.checks.push('existing static Assistant root saves its real multiline Native draft with the same generated package');
  await page.evaluate(() => window.templateHarness.unmount());
  const absent = await rpc('restart', {enabled:false});
  assert(absent.ok && !absent.result.instance_ids.includes('external'));
  const readStart = backend.calls.length;
  await page.evaluate(() => window.templateHarness.mount({enabled:false,staticRoot:true}));
  await until(() => page.getByTestId('assistant-input').inputValue(), value => value === draft, 'static draft changed after removing plugin');
  const restoredDraft = backend.calls.slice(readStart).find(call => call.command === 'ui_draft_read' && call.args.key.owner.instance_id === 'assistant_a');
  assert(restoredDraft, 'real static Assistant draft read not observed');
  assert.deepEqual(restoredDraft.args.key, savedDraft.args.key);
  await openCabinet();
  assert.equal(await page.locator('.progress-section').count(), 0);
  assert.equal(await page.getByTestId('ui-navigation-progress_surface').count(), 0);
  await page.evaluate(() => window.templateHarness.unmount());
  await rpc('restart');
  await page.evaluate(() => window.templateHarness.mount());
  await openRoute();
  report.checks.push('backend removal/re-add uses actual new catalog, preserves exact static draft key/value and does not invent a route or query');
  const negative = await connectPage(url + '?bad-api=1', true);
  await negative.waitForFunction(() => window.templateError || document.querySelector('[data-testid="ui-unavailable"]'));
  const rejection = await negative.locator('body').textContent();
  assert.match((await negative.evaluate(() => window.templateError)) ?? rejection, /ui_api|UI API|unsupported_api/i);
  assert.equal(await negative.locator('.progress-panel').count(), 0);
  await negative.close();
  report.checks.push('normal Shell registry rejects unsupported generated module UI API');
  const backendReport = await rpc('report');
  assert(backendReport.ok);
  assert.equal(backendReport.result.model_called, false);
  assert.deepEqual(backendReport.result.submits, []);
  await writeFile(join(evidence, 'backend.json'), JSON.stringify(backendReport.result, null, 2) + '\n');
  assert.deepEqual(report.errors, []);
  assert.deepEqual(report.externalRequests, []);
  assert(report.fonts.length >= 2 && report.fonts.every(font => font.status === 200));
  report.status = 'passed';
} catch (error) {
  report.error = String(error?.stack ?? error);
  if (page) {await page.screenshot({path: join(evidence, 'failure.png')}).catch(() => {}); await writeFile(join(evidence, 'failure.html'), await page.content()).catch(() => {});}
  process.exitCode = 1;
} finally {
  report.calls = backend?.calls ?? [];
  if (backend) {try {const response = await rpc('report'); if (response.ok) await writeFile(join(evidence, 'backend-final.json'), JSON.stringify(response.result, null, 2) + '\n');} catch {}}
  await browser?.close();
  await server?.close();
  try {await backend?.close();} catch (error) {report.cleanupError = String(error); report.status='failed'; process.exitCode=1;}
  await writeFile(join(evidence, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  console.log(`generated consumer ${report.status}: ${evidence}`);
}

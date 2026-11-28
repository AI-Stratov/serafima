import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdir, mkdtemp, readFile, realpath, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createServer} from 'vite';
import vue from '@vitejs/plugin-vue';
import {webkit} from 'playwright';
import {tokens} from '../../front/tokens.js';

const desktop = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const [consumerArg, evidenceArg] = process.argv.slice(2);
assert(consumerArg, 'Укажите consumer с распакованными UI packages');
const consumer = await realpath(resolve(consumerArg));
const evidence = evidenceArg ? resolve(evidenceArg) : await mkdtemp(join(tmpdir(), 'serafima-packed-evidence-'));
await mkdir(evidence, {recursive: true});

await writeFile(join(consumer, 'index.html'), '<!doctype html><html lang="ru"><head><meta charset="UTF-8"></head><body><div id="app"></div><script type="module" src="/entry.ts"></script></body></html>');
await writeFile(join(consumer, 'entry.ts'), `
import ${JSON.stringify(join(desktop, 'front/src/shell/appearance.ts'))};
import '@serafima/assistant-ui/dist/assistant-ui.css';
import {createApp, defineComponent, h, provide} from 'vue';
import {createMountScope, createUiPluginContext, UI_CONTEXT_KEY} from '@serafima/ui-sdk';
import assistant from '@serafima/assistant-ui';
import {productDesign} from ${JSON.stringify(join(desktop, 'front/src/shell/design.ts'))};
const owner = {source:'client',instance_id:'packed_assistant'};
const entry = ${JSON.stringify({conversation_id:'packed',turn_id:'packed-1',accepted_seq:1,execution_seq:1,state:'answered',cancel_requested:false,trigger:{kind:'user_input',input_id:'packed-input',text:'Проверь сборку'},reply:{reply_id:'packed-reply',text:['**Проверено**','','- Первый пункт','- Второй пункт','','```python','print("готово")','```','','длинно'.repeat(80)].join('\n'),handoff:'accepted'},error:null})};
const client = {snapshot:async()=>({cursor:1,connected:true,hello:{server_id:'fixture',conversations:[{conversation_id:'packed',title:'Сборка'}],default_conversation_id:'packed'},commands:[]}),history:async()=>({entries:[entry],next_before_seq:null}),get:async()=>entry,submit:async()=>({local_id:'local'}),cancel:async()=>null,retry:async()=>null,discard:async()=>null,subscribe:async()=>()=>{}};
createApp(defineComponent({setup(){provide(UI_CONTEXT_KEY,createUiPluginContext({bridge:{},mount:{owner,window_id:'main',surface_ref:{owner,kind:'surface',local_id:'assistant_panel'},scope_key:'packed',placement_ref:null,context_contract:'ui.empty.v1',generation:1},scope:createMountScope(),design:productDesign(),state:null,catalogToken:'packed',hostEpoch:'packed',catalogRevision:'packed',navigation:{openSurface:async()=>{}}}));return()=>h(assistant.components.AssistantPanel.component,{client,drafts:{read:async()=>null,save:async()=>{}}});}})).mount('#app');
`);

const sdk = join(consumer, 'node_modules/@serafima/ui-sdk/dist/index.js');
const assistant = join(consumer, 'node_modules/@serafima/assistant-ui/dist/index.js');
const css = join(consumer, 'node_modules/@serafima/assistant-ui/dist/assistant-ui.css');
const sourceHashes = {};
const errors = [];
const external = [];
const server = await createServer({
  root: consumer,
  plugins: [vue(), tokens(join(desktop, 'front/src/ds/tokens.json'))],
  resolve: {alias: [
    {find: '@serafima/ui-sdk', replacement: sdk},
    {find: '@serafima/assistant-ui/dist/assistant-ui.css', replacement: css},
    {find: '@serafima/assistant-ui', replacement: assistant},
  ]},
  server: {host: '127.0.0.1', port: 0, fs: {allow: [consumer, dirname(desktop)]}},
});
let browser;
let page;
const report = {status: 'failed', evidence, sourceHashes, scenes: [], cssNegativeDetected: false, errors, external};
try {
  for (const path of [sdk, assistant, css]) sourceHashes[path] = createHash('sha256').update(await readFile(path)).digest('hex');
  await server.listen();
  browser = await webkit.launch({headless: true});
  page = await browser.newPage({locale: 'ru-RU', timezoneId: 'Europe/Moscow'});
  page.setDefaultTimeout(10000);
  page.setDefaultNavigationTimeout(15000);
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (['http:', 'https:'].includes(url.protocol) && !['127.0.0.1', 'localhost'].includes(url.hostname)) {
      external.push(url.href);
      await route.abort();
    } else await route.continue();
  });
  const address = server.httpServer.address();
  assert(address && typeof address === 'object');
  for (const [theme, width, height] of [['light', 420, 640], ['dark', 320, 400]]) {
    await page.setViewportSize({width, height});
    await page.goto(`http://127.0.0.1:${address.port}`);
    await page.waitForSelector('[data-testid="assistant-reply"] pre code');
    await page.evaluate(async theme => {
      document.documentElement.dataset.theme = theme;
      await document.fonts.load('400 14px Commissioner', 'Жж Aa');
      await document.fonts.ready;
    }, theme);
    const measurements = await measure(page);
    assertAppearance(measurements);
    assert.equal(await page.locator('[data-testid="assistant-reply"] strong').textContent(), 'Проверено');
    assert.equal(await page.locator('[data-testid="assistant-reply"] li').count(), 2);
    await page.screenshot({path: join(evidence, `${theme}-${width}.png`)});
    await writeFile(join(evidence, `${theme}-${width}.html`), await page.content());
    report.scenes.push({theme, width, height, measurements});
  }
  await page.evaluate(() => {for (const sheet of document.styleSheets) sheet.disabled = true;});
  try {assertAppearance(await measure(page));} catch {report.cssNegativeDetected = true;}
  assert(report.cssNegativeDetected, 'Отсутствие CSS не обнаружено');
  assert.deepEqual(errors, []);
  assert.deepEqual(external, []);
  report.status = 'passed';
} catch (error) {
  report.error = String(error?.stack ?? error);
  if (page) {
    await page.screenshot({path: join(evidence, 'failure.png')}).catch(() => {});
    await writeFile(join(evidence, 'failure.html'), await page.content()).catch(() => {});
  }
  process.exitCode = 1;
} finally {
  await browser?.close();
  await server.close();
  await writeFile(join(evidence, 'report.json'), `${JSON.stringify(report, null, 2)}\n`);
  console.log(`packed-render ${report.status}: ${evidence}`);
}

async function measure(page) {
  return page.evaluate(() => {
    const panel = document.querySelector('[data-testid="assistant-panel"]');
    const editor = document.querySelector('textarea');
    const body = getComputedStyle(document.body);
    const bounds = editor.getBoundingClientRect();
    return {
      display: getComputedStyle(panel).display,
      font: getComputedStyle(editor).fontFamily,
      loadedFaces: Array.from(document.fonts).filter(face => face.family.includes('Commissioner') && face.status === 'loaded').length,
      background: body.backgroundColor,
      overflow: document.documentElement.scrollWidth > innerWidth,
      editorInside: bounds.left >= 0 && bounds.right <= innerWidth && bounds.top >= 0 && bounds.bottom <= innerHeight,
      ink: getComputedStyle(document.documentElement).getPropertyValue('--ink').trim(),
    };
  });
}

function assertAppearance(values) {
  assert.equal(values.display, 'flex');
  assert(values.font.includes('Commissioner'));
  assert(values.loadedFaces > 0);
  assert.notEqual(values.background, 'rgba(0, 0, 0, 0)');
  assert(values.ink);
  assert.equal(values.overflow, false);
  assert.equal(values.editorInside, true);
}

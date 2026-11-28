import {createServer, type IncomingMessage, type Server, type ServerResponse} from 'node:http';
import {createReadStream, existsSync, mkdirSync, statSync, writeFileSync} from 'node:fs';
import {extname, join, normalize, resolve, sep} from 'node:path';
import {webkit, type Browser, type BrowserContext, type Page} from 'playwright';
import {FIXTURE_SURFACES, FakeBridge, type InvokePayload, type InvokeResult} from './bridge';

const MIME: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
};


export function serveDist(distDir: string): Promise<{server: Server; url: string}> {
  const root = resolve(distDir);
  const server = createServer((request: IncomingMessage, response: ServerResponse) => {
    const path = decodeURIComponent((request.url ?? '/').split('?')[0] ?? '/');
    const target = normalize(join(root, path));
    if (!target.startsWith(root + sep) && target !== root) {
      response.writeHead(403).end();
      return;
    }
    const file = existsSync(target) && statSync(target).isFile() ? target : join(root, 'shell.html');
    response.writeHead(200, {'content-type': MIME[extname(file)] ?? 'application/octet-stream'});
    createReadStream(file).pipe(response);
  });
  return new Promise(done => server.listen(0, '127.0.0.1', () => done({server, url: `http://127.0.0.1:${(server.address() as {port: number}).port}`})));
}

interface NativeFixtureWindow {
  __native_invoke: (payload: InvokePayload) => Promise<InvokeResult>;
  __native_fire: (event: string, payload: unknown) => void;
  __TAURI__: {
    core: {invoke: (command: string, args?: Record<string, unknown>) => Promise<unknown>};
    event: {listen: (event: string, handler: (event: {payload: unknown}) => void) => Promise<() => void>};
  };
}

const SHIM = () => {
  const fixture = window as unknown as NativeFixtureWindow;
  const listeners = new Map<string, Array<(event: {payload: unknown}) => void>>();
  fixture.__native_fire = (event, payload) => {
    for (const handler of [...(listeners.get(event) ?? [])]) handler({payload});
  };
  fixture.__TAURI__ = {
    core: {
      invoke: (command, args) => fixture.__native_invoke({command, args: args ?? {}}).then(response => {
        if (!response.ok) throw {code: response.code, message: response.message};
        return response.result;
      }),
    },
    event: {
      listen: (event, handler) => {
        const list = listeners.get(event) ?? [];
        list.push(handler);
        listeners.set(event, list);
        return Promise.resolve(() => listeners.set(event, (listeners.get(event) ?? []).filter(item => item !== handler)));
      },
    },
  };
};

const BOOT_SELECTOR = '[data-testid="ui-unavailable"], .layout, .progress-panel, [data-testid="assistant-panel"]';

export interface BootOutcome {
  readonly bootOk: boolean;
  readonly bootError: string | null;
  readonly root: {readonly owner: string; readonly localId: string} | null;
  readonly assistantInstances: ReadonlyArray<{readonly instance_id: string; readonly surface: string; readonly mounted: boolean}>;
  readonly consoleLog: readonly string[];
}

interface CapturedPage {
  readonly page: Page;
  close(): Promise<void>;
}

async function openPage(distUrl: string, bridge: FakeBridge, consoleLog: string[]): Promise<CapturedPage> {
  const browser: Browser = await webkit.launch({headless: true});
  const context: BrowserContext = await browser.newContext({locale: 'ru-RU', timezoneId: 'Europe/Moscow'});
  const page = await context.newPage();
  page.on('console', message => consoleLog.push(`[console:${message.type()}] ${message.text()}`));
  page.on('pageerror', error => consoleLog.push(`[pageerror] ${error.message}`));
  page.on('requestfailed', request => consoleLog.push(`[requestfailed] ${request.url()} ${request.failure()?.errorText ?? ''}`));
  await page.exposeFunction('__native_invoke', (payload: {command: string; args: Record<string, unknown>}) => bridge.handle(payload));
  await page.addInitScript(SHIM);
  await page.goto(`${distUrl}/shell.html`, {waitUntil: 'load'});
  return {page, close: async () => { await context.close(); await browser.close(); }};
}


const OPEN_ASSISTANT = () => {
  (window as unknown as NativeFixtureWindow).__native_fire('ui://open-surface', {
    surface: {owner: {source: 'client', instance_id: 'assistant_a'}, kind: 'surface', local_id: 'assistant_panel'},
    context: {},
  });
};

export async function runComposition(options: {distDir: string; composition: string; openAssistant?: boolean; evidenceDir?: string; timeoutMs?: number}): Promise<BootOutcome> {
  const bridge = new FakeBridge();
  const consoleLog: string[] = [];
  const {server, url} = await serveDist(options.distDir);
  let captured: CapturedPage | null = null;
  try {
    captured = await openPage(url, bridge, consoleLog);
    const page = captured.page;
    await page.waitForSelector(BOOT_SELECTOR, {timeout: options.timeoutMs ?? 15000}).catch(() => undefined);
    const state = await page.evaluate((markers: Array<{instance: string; localId: string; marker: string}>) => {
      const visible = (element: Element | null) => Boolean(element && (element.checkVisibility?.() ?? true));
      const root = markers.find(item => visible(document.querySelector(item.marker))) ?? null;
      const unavailable = document.querySelector('[data-testid="ui-unavailable"]');
      return {
        rootMarker: root ? {instance: root.instance, localId: root.localId} : null,
        unavailableReason: unavailable ? (unavailable.querySelector('.reason')?.textContent ?? '').trim() : null,
        appEmpty: (document.querySelector('#app')?.children.length ?? 0) === 0,
      };
    }, FIXTURE_SURFACES.map(item => ({instance: `${item.owner.source}:${item.owner.instance_id}`, localId: item.localId, marker: item.marker})));

    let assistantInstances: BootOutcome['assistantInstances'] = [];
    if (options.openAssistant && state.rootMarker) {
      await page.evaluate(OPEN_ASSISTANT);
      const mounted = await page.waitForSelector('[data-testid="assistant-panel"]', {timeout: options.timeoutMs ?? 10000}).then(() => true).catch(() => false);
      assistantInstances = [{instance_id: 'assistant_a', surface: 'assistant_panel', mounted}];
    }

    const pageErrors = consoleLog.filter(line => line.startsWith('[pageerror]') || line.startsWith('[console:error]'));
    const bootOk = Boolean(state.rootMarker) && !state.unavailableReason && assistantInstances.every(item => item.mounted);
    const bootError = state.unavailableReason
      ?? (state.rootMarker ? null : (pageErrors[0]?.replace(/^\[(pageerror|console:error)\]\s*/, '') ?? (state.appEmpty ? 'page did not mount any content' : 'root surface marker not found')));
    if (options.evidenceDir) {
      await writeEvidence(options.evidenceDir, options.composition, consoleLog.join('\n') + '\n', bootOk ? null : {page, dom: await page.content()});
    }
    return {bootOk, bootError, root: state.rootMarker ? {owner: state.rootMarker.instance, localId: state.rootMarker.localId} : null, assistantInstances, consoleLog};
  } finally {
    await captured?.close();
    await new Promise<void>(done => server.close(() => done()));
  }
}

async function writeEvidence(evidenceDir: string, composition: string, consoleLog: string, failure: {page: Page; dom: string} | null): Promise<void> {
  mkdirSync(evidenceDir, {recursive: true});
  writeFileSync(join(evidenceDir, `${composition}.console.log`), consoleLog, 'utf8');
  if (!failure) {
    return;
  }
  writeFileSync(join(evidenceDir, `${composition}.dom.html`), failure.dom, 'utf8');
  await failure.page.screenshot({path: join(evidenceDir, `${composition}.png`), fullPage: true}).catch(() => undefined);
}

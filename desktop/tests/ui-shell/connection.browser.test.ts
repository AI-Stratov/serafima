import {afterEach, expect, test} from 'vitest';
import {page as browserPage} from 'vitest/browser';
import {render} from 'vitest-browser-vue';
import '../../front/src/shell/appearance';
import ConnectionSetup from '../../front/src/distribution/ConnectionSetup.vue';
import RemoteShell from '../../front/src/distribution/RemoteShell.vue';
import {makeCatalog} from './fixtures';

const mounted: Array<{unmount(): void}> = [];
const originalViewport = {width: innerWidth, height: innerHeight};
afterEach(async () => {
  for (const item of mounted.splice(0)) item.unmount();
  delete (window as unknown as {__TAURI__?: unknown}).__TAURI__;
  document.documentElement.removeAttribute('data-theme');
  await browserPage.viewport(originalViewport.width, originalViewport.height);
});

const descriptor = JSON.stringify({schema: 'serafima.remote-connection/1', server_id: 'fixture', url: 'wss://fixture.invalid/ui/v1/ws', fingerprint: 'a'.repeat(64)});
const canary = 'first-run-private-canary';
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => {resolve = done; reject = fail;});
  return {promise, resolve, reject};
}
function fixture(handler: (command: string, input: Record<string, unknown>) => Promise<unknown>) {
  const calls: Array<{command: string; input: Record<string, unknown>}> = [];
  (window as unknown as {__TAURI__?: unknown}).__TAURI__ = {
    core: {invoke: async (command: string, input: Record<string, unknown> = {}) => {calls.push({command, input}); return handler(command, input);}},
    event: {listen: async () => () => {}},
  };
  return calls;
}
async function setup() {
  const result = await render(ConnectionSetup, {props: {state: 'setup_required', issue: null}});
  mounted.push(result);
  return result;
}
async function enter(page: Awaited<ReturnType<typeof setup>>) {
  await page.getByTestId('connection-descriptor').fill(descriptor);
  await page.getByTestId('connection-token').fill(canary);
}

test('clean remote entry waits for bootstrap status without starting the chat and clears its secret before native setup awaits', async () => {
  const hold = deferred<unknown>();
  let emptyAtInvoke = false;
  const calls = fixture(async command => {
    if (command === 'ui_connection_status') return {state: 'setup_required', issue: null};
    if (command === 'ui_connection_setup') {emptyAtInvoke = (document.querySelector('[data-testid="connection-token"]') as HTMLInputElement).value === ''; return hold.promise;}
    if (command === 'ui_connection_restart') return null;
    throw new Error('Unexpected operation');
  });
  const page = await render(RemoteShell); mounted.push(page);
  await expect.element(page.getByTestId('connection-descriptor')).toBeVisible();
  expect(calls.map(call => call.command)).toEqual(['ui_connection_status']);
  await enter(page);
  await page.getByTestId('connection-submit').click();
  expect(emptyAtInvoke).toBe(true);
  await expect.element(page.getByTestId('connection-token')).toHaveValue('');
  await expect.element(page.getByTestId('connection-submit')).toBeDisabled();
  hold.resolve({status: 'saved', restart_required: true});
  await expect.element(page.getByTestId('connection-restart')).toBeVisible();
  expect(calls.find(call => call.command === 'ui_connection_setup')?.input).toEqual({descriptor, token: canary});
  expect(calls.some(call => call.command === 'ui_catalog_get')).toBe(false);
  await page.getByTestId('connection-restart').click();
  expect(calls.map(call => call.command)).toEqual(['ui_connection_status', 'ui_connection_setup', 'ui_connection_restart']);
  expect(document.querySelector('.shell')).toBeNull();
});

test.each(['invalid_descriptor', 'untrusted-code-' + canary])('a rejected setup clears the token and shows only safe user text for %s', async code => {
  const calls = fixture(async command => {
    if (command === 'ui_connection_setup') throw {code, message: canary};
    if (command === 'ui_connection_status') return {state: 'setup_required', issue: null};
    throw new Error('Unexpected operation');
  });
  const page = await setup(); await enter(page);
  await page.getByTestId('connection-submit').click();
  await expect.element(page.getByTestId('connection-error')).toBeVisible();
  await expect.element(page.getByTestId('connection-token')).toBeEnabled();
  await expect.element(page.getByTestId('connection-token')).toHaveValue('');
  expect(document.body.textContent).not.toContain(canary);
  expect(calls.map(call => call.command)).toEqual(['ui_connection_setup', 'ui_connection_status']);
});

test('an unknown save outcome checks status and offers a restart without replaying the key or mounting a second controller', async () => {
  const calls = fixture(async command => {
    if (command === 'ui_connection_setup') throw {code: 'outcome_unknown', message: canary};
    if (command === 'ui_connection_status') return {state: 'ready', issue: null};
    throw new Error('Unexpected operation');
  });
  const page = await setup(); await enter(page);
  await page.getByTestId('connection-submit').click();
  await expect.element(page.getByTestId('connection-restart')).toBeVisible();
  expect(calls.map(call => call.command)).toEqual(['ui_connection_setup', 'ui_connection_status']);
  expect(document.querySelector('.shell')).toBeNull();
  expect(document.body.textContent).not.toContain(canary);
});

test('unconfirmed status prevents secret replay until an explicit public status check succeeds', async () => {
  let confirmed = false;
  const calls = fixture(async command => {
    if (command === 'ui_connection_setup') throw {code: 'outcome_unknown', message: canary};
    if (command === 'ui_connection_status') {if (!confirmed) throw new Error(canary); return {state: 'setup_required', issue: null};}
    throw new Error('Unexpected operation');
  });
  const page = await setup(); await enter(page);
  await page.getByTestId('connection-submit').click();
  await expect.element(page.getByTestId('connection-check-saved')).toBeEnabled();
  await expect.element(page.getByTestId('connection-token')).toBeDisabled();
  confirmed = true;
  await page.getByTestId('connection-check-saved').click();
  await expect.element(page.getByTestId('connection-token')).toBeEnabled();
  expect(calls.filter(call => call.command === 'ui_connection_setup')).toHaveLength(1);
});

test('blocked remote entry offers a readonly support report without exposing setup or resetting existing data', async () => {
  const report = {schema: 'serafima.support-report/1', checks: [{id: 'config', status: 'failed', code: 'config_invalid'}]};
  const calls = fixture(async command => {
    if (command === 'ui_connection_status') return {state: 'blocked', issue: 'config_invalid'};
    if (command === 'ui_support_report') return report;
    throw new Error('Unexpected operation');
  });
  const page = await render(RemoteShell); mounted.push(page);
  await expect.element(page.getByTestId('connection-blocked')).toMatchTextContent('Данные подключения повреждены');
  expect(document.querySelector('[data-testid="connection-token"]')).toBeNull();
  await page.getByTestId('connection-support').click();
  await expect.element(page.getByTestId('connection-report')).toHaveValue(JSON.stringify(report, null, 2));
  expect((page.getByTestId('connection-report').element() as HTMLTextAreaElement).readOnly).toBe(true);
  expect(calls.map(call => call.command)).toEqual(['ui_connection_status', 'ui_support_report']);
});

test('opening diagnostics clears an unsubmitted key before awaiting the report', async () => {
  let emptyAtInvoke = false;
  const calls = fixture(async command => {
    if (command === 'ui_support_report') {
      emptyAtInvoke = (document.querySelector('[data-testid="connection-token"]') as HTMLInputElement).value === '';
      return {schema: 'serafima.support-report/1', issues: []};
    }
    throw new Error('Diagnostics must not submit the key');
  });
  const page = await setup(); await enter(page);
  await page.getByTestId('connection-support').click();
  await expect.element(page.getByTestId('connection-report')).toBeVisible();
  expect(emptyAtInvoke).toBe(true);
  await expect.element(page.getByTestId('connection-token')).toHaveValue('');
  expect(calls.map(call => call.command)).toEqual(['ui_support_report']);
});

test('page hiding and component disposal clear an unsubmitted key', async () => {
  fixture(async () => {throw new Error('No native operation expected');});
  const page = await setup(); await enter(page);
  window.dispatchEvent(new Event('pagehide'));
  await expect.element(page.getByTestId('connection-token')).toHaveValue('');
  await page.getByTestId('connection-token').fill(canary);
  const input = page.getByTestId('connection-token').element() as HTMLInputElement;
  page.unmount();
  expect(input.value).toBe('');
});

test('a setup rejected after disposal does not start recovery calls or replay the secret', async () => {
  const hold = deferred<unknown>();
  const calls = fixture(async command => {
    if (command === 'ui_connection_setup') return hold.promise;
    throw new Error('Disposed setup must not start another native operation');
  });
  const page = await setup(); await enter(page);
  await page.getByTestId('connection-submit').click();
  const input = page.getByTestId('connection-token').element() as HTMLInputElement;
  page.unmount();
  hold.reject({code: 'outcome_unknown', message: canary});
  await hold.promise.catch(() => undefined);
  await new Promise<void>(done => requestAnimationFrame(() => done()));
  expect(input.value).toBe('');
  expect(calls.map(call => call.command)).toEqual(['ui_connection_setup']);
});

test('configured remote entry mounts the existing shell once and a late disposed bootstrap read cannot start it', async () => {
  const hold = deferred<unknown>();
  const calls = fixture(async command => {
    if (command === 'ui_connection_status') return hold.promise;
    if (command === 'ui_catalog_get') return makeCatalog({instanceIds: ['ui_fixtures', 'formatter_a']});
    if (command === 'ui_query') return {rows: []};
    throw new Error('Unexpected operation');
  });
  const disposed = await render(RemoteShell);
  await expect.element(disposed.getByTestId('connection-loading')).toBeVisible();
  disposed.unmount();
  hold.resolve({state: 'ready', issue: null});
  await hold.promise;
  await new Promise<void>(done => requestAnimationFrame(() => done()));
  expect(calls.map(call => call.command)).toEqual(['ui_connection_status']);
  const page = await render(RemoteShell); mounted.push(page);
  await expect.element(page.getByTestId('progress-sidebar-items')).toBeInTheDocument();
  const original = page.getByTestId('progress-sidebar-items').element();
  await browserPage.viewport(760, 720);
  expect(page.getByTestId('progress-sidebar-items').element()).toBe(original);
  expect(calls.filter(call => call.command === 'ui_catalog_get')).toHaveLength(1);
});

test.each([{width: 760, theme: 'light'}, {width: 320, theme: 'dark'}])('setup fields remain contained and readable at $width pixels in $theme', async ({width, theme}) => {
  fixture(async () => {throw new Error('No native operation expected');});
  await browserPage.viewport(width, 480);
  document.documentElement.setAttribute('data-theme', theme);
  const page = await setup();
  await page.getByTestId('connection-descriptor').fill(descriptor);
  const container = page.getByTestId('connection-setup').element() as HTMLElement;
  expect(container.scrollWidth).toBeLessThanOrEqual(container.clientWidth + 1);
  const hint = container.querySelector('.connection-hint')!;
  const canvas = document.createElement('canvas'); canvas.width = canvas.height = 1;
  const context = canvas.getContext('2d')!;
  const backdrop = getComputedStyle(document.body).backgroundColor;
  const sample = (color: string, background = backdrop) => {context.clearRect(0, 0, 1, 1); context.fillStyle = background; context.fillRect(0, 0, 1, 1); context.fillStyle = color; context.fillRect(0, 0, 1, 1); return context.getImageData(0, 0, 1, 1).data;};
  const luminance = (channels: Uint8ClampedArray) => Array.from(channels).slice(0, 3).map(channel => {const value = channel / 255; return value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;}).reduce((value, channel, index) => value + channel * [.2126, .7152, .0722][index]!, 0);
  expect(luminance(sample('color(srgb 1 1 1)', 'white'))).toBeCloseTo(1, 6);
  expect(Array.from(sample('color(srgb 0 0 0 / .5)', 'white')).slice(0, 3).every(channel => channel >= 127 && channel <= 128)).toBe(true);
  expect(sample(backdrop)[3]).toBe(255);
  const foreground = luminance(sample(getComputedStyle(hint).color)), background = luminance(sample(backdrop));
  expect((Math.max(foreground, background) + .05) / (Math.min(foreground, background) + .05)).toBeGreaterThanOrEqual(4.5);
  for (const id of ['connection-descriptor', 'connection-token']) {
    const input = page.getByTestId(id).element();
    const box = input.getBoundingClientRect();
    expect(box.left).toBeGreaterThanOrEqual(0);
    expect(box.right).toBeLessThanOrEqual(width);
    expect(parseFloat(getComputedStyle(input).fontSize)).toBeGreaterThanOrEqual(14);
  }
});

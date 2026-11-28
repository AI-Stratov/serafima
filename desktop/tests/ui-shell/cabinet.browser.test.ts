import {afterEach, expect, test} from 'vitest';
import {page as browserPage} from 'vitest/browser';
import {render} from 'vitest-browser-vue';
import {UiSdkError, type JsonObject, type UiBridge, type UiCommandStatus} from '@serafima/ui-sdk';
import '../../front/src/shell/appearance';
import Shell from '../../front/src/shell/Shell.vue';
import {parseClientProfile} from '../../front/src/shell/registry';
import {productBridge} from '../../front/src/shell/product';
import {makeCatalog} from './fixtures';

const mounted: Array<{unmount(): void}> = [];
const viewport = {width: window.innerWidth, height: window.innerHeight};
afterEach(async () => {
  for (const item of mounted.splice(0)) item.unmount();
  delete (window as unknown as {__TAURI__?: unknown}).__TAURI__;
  document.documentElement.removeAttribute('data-theme');
  await browserPage.viewport(viewport.width, viewport.height);
});

const profile = () => parseClientProfile({
  version: 1,
  client_instances: [
    {instance_id: 'assistant_a', module_id: 'assistant-ui', config: {}, bindings: {}},
    {instance_id: 'cabinet_a', module_id: 'cabinet-ui', config: {}, bindings: {primary: {endpoint: 'primary', instance_id: 'gitlab'}}},
  ],
  windows: [{window_id: 'main', root_surface: {owner: {source: 'client', instance_id: 'assistant_a'}, kind: 'surface', local_id: 'assistant_panel'}}],
  roles: [{role: 'navigation', providers: [{source: 'client', instance_id: 'cabinet_a'}]}],
  selections: [],
});

const canonicalDraft = {
  owner: {source: 'client', instance_id: 'assistant_a'},
  surface: {owner: {source: 'client', instance_id: 'assistant_a'}, kind: 'surface', local_id: 'assistant_panel'},
  context_contract: 'ui.empty.v1',
  scope_key: 'assistant:a',
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {resolve = yes; reject = no;});
  return {promise, resolve, reject};
}

function fixture() {
  const calls = {queries: [] as Array<{id: string; input: JsonObject}>, commands: [] as Array<{id: string; input: JsonObject; revision: string | null}>, credentials: [] as Array<{operation: string; input: JsonObject}>, docs: [] as Array<{binding: unknown; doc: string; section: string}>, drafts: [] as Array<{key: unknown; value: unknown}>, reads: [] as unknown[], text: [] as string[], subscriptions: 0, unsubscribes: 0, catalogs: 0};
  const state = {offline: false, connection: {configured: false, instance_url: null as string | null, resource_revision: 'g0'}, deadline: '300', settingsRevision: 's0', draft: 'Старый черновик', receipt: null as JsonObject | null};
  const catalog = makeCatalog({instanceIds: ['gitlab'], kCatalog: {documents: [{doc_id: 'integration.gitlab:usage', doc_revision: 1, instance_ids: ['gitlab'], title: 'GitLab'} as never]}});
  const bridge: UiBridge = {
    catalogGet: async () => {calls.catalogs++; if (state.offline) throw new Error('offline'); return catalog;},
    query: async (_ctx, id, input): Promise<JsonObject> => {
      calls.queries.push({id, input});
      if (id === 'connection') return {...state.connection};
      if (id === 'settings') return {review_deadline_seconds: state.deadline, resource_revision: state.settingsRevision};
      if (id === 'connection_check') return {status: 'connected', instance_url: state.connection.instance_url, user_id: 12, username: 'reviewer'};
      if (id === 'connection_request') return state.receipt ? {status: 'done', receipt: state.receipt} : {status: 'not_recorded'};
      throw new Error('unexpected query');
    },
    command: async (_ctx, id, input, revision) => {
      calls.commands.push({id, input, revision});
      if (revision !== state.settingsRevision) throw new UiSdkError('stale_revision', 'server error must not be echoed');
      const before = state.settingsRevision;
      state.settingsRevision = 's1';
      state.deadline = input['review_deadline_seconds'] as string;
      return {operation_id: 'op', status: 'known', error: null, receipt: {request_id: 'setting-request', command_id: id, input, before_revision: before, resource_revision: state.settingsRevision, changed: true, result: {review_deadline_seconds: state.deadline}}} as UiCommandStatus;
    },
    credentialCommand: async (_ctx, operation, input) => {
      calls.credentials.push({operation, input});
      state.connection = {configured: operation === 'gitlab.credentials.replace', instance_url: operation === 'gitlab.credentials.replace' ? input['base_url'] as string : null, resource_revision: operation === 'gitlab.credentials.replace' ? 'g1' : 'g2'};
      state.receipt = {...state.connection, request_id: input['request_id']!, changed: true};
      return state.receipt;
    },
    commandStatus: async () => {throw new Error('not used');},
    retryCommand: async () => {throw new Error('not used');},
    docsRead: async (ctx, input) => {calls.docs.push({binding: ctx.binding, doc: input.doc_id, section: input.section_id}); return {text: '# Подключение GitLab\n\nВведите **адрес** и ключ.\n\n- Сохраните\n- Проверьте\n\n```text\nБез секретов\n```\n\n<img src="https://outside.invalid/test" onerror="window.cabinetUnsafe=true"><script>window.cabinetUnsafe=true</script>'};},
    draftRead: async (_ctx, key) => {calls.reads.push(key); if (JSON.stringify(key) !== JSON.stringify(canonicalDraft)) throw new Error('declared draft key changed'); return {text: state.draft};},
    draftSave: async (_ctx, key, value) => {calls.drafts.push({key, value}); state.draft = (value as JsonObject)['text'] as string;},
    draftDelete: async () => {},
    openSurface: async () => {},
  };
  (window as unknown as {__TAURI__?: unknown}).__TAURI__ = {
    core: {invoke: async (command: string) => {
      calls.text.push(command);
      if (command === 'ui_text_snapshot') {
        const hello = {server_id: 'server', conversations: [{conversation_id: 'a', title: 'Разговор'}], default_conversation_id: 'a'};
        return {cursor: 0, connected: !state.offline, hello: state.offline ? null : hello, remembered_directory: hello, commands: []};
      }
      if (command === 'ui_text_read') return {entries: [], next_before_seq: null};
      throw new Error('unexpected text operation');
    }},
    event: {listen: async (event: string) => {
      if (event === 'ui://text-event') calls.subscriptions++;
      return () => {if (event === 'ui://text-event') calls.unsubscribes++;};
    }},
  };
  return {bridge, calls, state};
}

async function shell(value = fixture()) {
  const result = await render(Shell, {props: {profile: profile(), bridge: value.bridge}});
  mounted.push(result);
  await expect.element(result.getByTestId('assistant-input')).toHaveValue('Старый черновик');
  return {...value, page: result};
}

async function cabinet(value = fixture()) {
  const result = await shell(value);
  await result.page.getByTestId('ui-navigation-cabinet').click();
  await expect.element(result.page.getByTestId('cabinet')).toBeVisible();
  await expect.element(result.page.getByTestId('cabinet-save-connection')).toBeDisabled();
  return result;
}

test('navigation preserves the exact old draft identity and a held write without remounting chat', async () => {
  const f = fixture();
  const hold = deferred<void>();
  f.bridge.draftSave = async (_ctx, key, value) => {
    f.calls.drafts.push({key, value});
    if (f.calls.drafts.length === 1) await hold.promise;
    f.state.draft = (value as JsonObject)['text'] as string;
  };
  const {page, calls} = await shell(f);
  const input = page.getByTestId('assistant-input').element();
  await page.getByTestId('assistant-input').fill('Новый первый текст');
  await expect.poll(() => calls.drafts.length).toBe(1);
  await page.getByTestId('assistant-input').fill('Новый последний текст');
  await page.getByTestId('ui-navigation-cabinet').click();
  await expect.element(page.getByTestId('cabinet')).toBeVisible();
  hold.resolve();
  await expect.poll(() => calls.drafts.length).toBe(2);
  await expect.poll(() => f.state.draft).toBe('Новый последний текст');
  await page.getByTestId('ui-navigation-assistant_panel').click();
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('Новый последний текст');
  expect(page.getByTestId('assistant-input').element()).toBe(input);
  expect(calls.reads).toEqual([canonicalDraft]);
  expect(calls.drafts.map(value => value.key)).toEqual([canonicalDraft, canonicalDraft]);
  expect(calls.subscriptions).toBe(1);
  expect(calls.unsubscribes).toBe(0);
});

test('cold offline cabinet leaves chat and old draft usable without backend calls or a fake catalog', async () => {
  const f = fixture(); f.state.offline = true;
  const {page, calls} = await cabinet(f);
  await expect.element(page.getByTestId('cabinet-connection-error')).toMatchTextContent(/Нет связи с сервером/);
  expect(calls.queries).toEqual([]);
  await page.getByTestId('cabinet-tab-capabilities').click();
  await expect.element(page.getByText('Список будет доступен после подключения к серверу.')).toBeVisible();
  await page.getByTestId('ui-navigation-assistant_panel').click();
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('Старый черновик');
  await expect.element(page.getByTestId('assistant-connection')).toHaveTextContent('Нет связи');
  f.state.offline = false;
  await page.getByTestId('ui-catalog-refresh').click();
  await expect.poll(() => calls.catalogs).toBe(2);
  await page.getByTestId('ui-navigation-cabinet').click();
  await expect.element(page.getByTestId('cabinet-connection-status')).toMatchTextContent(/Ключ доступа не задан/);
  expect(calls.queries.some(value => value.id === 'connection')).toBe(true);
});

test('credentials go once through the dedicated channel, clear before acknowledgement and require a separate connection check', async () => {
  const f = fixture(); const hold = deferred<JsonObject>();
  f.bridge.credentialCommand = async (_ctx, operation, input) => {f.calls.credentials.push({operation, input}); return hold.promise;};
  const {page, calls} = await cabinet(f);
  await page.getByTestId('cabinet-url').fill('https://git.example.ru');
  await page.getByTestId('cabinet-token').fill('ephemeral-secret-canary');
  await page.getByTestId('cabinet-save-connection').click();
  await expect.poll(() => calls.credentials.length).toBe(1);
  await expect.element(page.getByTestId('cabinet-token')).toHaveValue('');
  expect(calls.commands).toEqual([]);
  expect(calls.drafts).toEqual([]);
  const request = calls.credentials[0]!;
  expect(request.operation).toBe('gitlab.credentials.replace');
  expect(request.input).toMatchObject({base_url: 'https://git.example.ru', token: 'ephemeral-secret-canary', expected_resource_revision: 'g0'});
  hold.resolve({request_id: request.input['request_id']!, configured: true, instance_url: 'https://git.example.ru', resource_revision: 'g1', changed: true});
  await expect.element(page.getByTestId('cabinet-connection-notice')).toMatchTextContent(/Подключение сохранено/);
  expect(page.getByTestId('cabinet-connection-status').element().textContent).not.toContain('Подключено:');
  await page.getByTestId('cabinet-check-connection').click();
  await expect.element(page.getByTestId('cabinet-connection-status')).toHaveTextContent('Подключено: reviewer');
  expect(calls.queries.filter(value => value.id === 'connection_check')).toHaveLength(1);
});

test('leaving cabinet clears the secret field and does not persist it as a draft', async () => {
  const {page, calls} = await cabinet();
  await page.getByTestId('cabinet-token').fill('never-persist-this');
  const input = page.getByTestId('cabinet-token').element() as HTMLInputElement;
  await page.getByTestId('ui-navigation-assistant_panel').click();
  expect(input.value).toBe('');
  expect(calls.credentials).toEqual([]);
  expect(calls.drafts).toEqual([]);
  await page.getByTestId('ui-navigation-cabinet').click();
  await expect.element(page.getByTestId('cabinet-token')).toHaveValue('');
});

test('lost credential acknowledgement recovers its public receipt without replaying the secret', async () => {
  const f = fixture();
  const write = f.bridge.credentialCommand!;
  f.bridge.credentialCommand = async (...args) => {await write(...args); throw new Error('untrusted failure contains secret-canary');};
  const {page, calls} = await cabinet(f);
  await page.getByTestId('cabinet-url').fill('https://git.example.ru');
  await page.getByTestId('cabinet-token').fill('secret-canary');
  await page.getByTestId('cabinet-save-connection').click();
  await expect.element(page.getByTestId('cabinet-connection-error')).toMatchTextContent(/Не удалось подтвердить действие/);
  expect(page.getByTestId('cabinet').element().textContent).not.toContain('secret-canary');
  await page.getByTestId('cabinet-refresh-connection').click();
  await expect.element(page.getByTestId('cabinet-connection-notice')).toMatchTextContent(/Изменение подключения подтверждено/);
  expect(calls.credentials).toHaveLength(1);
  expect(calls.queries.find(value => value.id === 'connection_request')?.input).toEqual({request_id: calls.credentials[0]!.input['request_id']});
});

test('credential removal uses the revision and separate channel without an empty-token replacement', async () => {
  const f = fixture(); f.state.connection = {configured: true, instance_url: 'https://git.example.ru', resource_revision: 'g1'};
  const {page, calls} = await cabinet(f);
  await page.getByTestId('cabinet-remove-connection').click();
  await expect.element(page.getByTestId('cabinet-connection-notice')).toMatchTextContent(/Ключ удалён/);
  expect(calls.credentials).toHaveLength(1);
  expect(calls.credentials[0]).toMatchObject({operation: 'gitlab.credentials.remove', input: {expected_resource_revision: 'g1'}});
  expect(Object.keys(calls.credentials[0]!.input).sort()).toEqual(['expected_resource_revision', 'request_id']);
  expect(calls.commands).toEqual([]);
});

test('settings use the real revision and stale changes remain an error until reloaded', async () => {
  const f = fixture(); const {page, calls} = await cabinet(f);
  await page.getByTestId('cabinet-tab-settings').click();
  await expect.element(page.getByTestId('cabinet-deadline')).toBeEnabled();
  await page.getByTestId('cabinet-deadline').selectOptions('60');
  f.state.settingsRevision = 's-other';
  await page.getByTestId('cabinet-save-settings').click();
  await expect.element(page.getByTestId('cabinet-settings-error')).toMatchTextContent(/уже изменилась/);
  expect(calls.commands[0]).toEqual({id: 'set_review_deadline', input: {review_deadline_seconds: '60'}, revision: 's0'});
  await page.getByTestId('cabinet-refresh-settings').click();
  await expect.element(page.getByTestId('cabinet-deadline')).toHaveValue('300');
  await page.getByTestId('cabinet-deadline').selectOptions('600');
  await page.getByTestId('cabinet-save-settings').click();
  await expect.element(page.getByTestId('cabinet-settings-notice')).toMatchTextContent(/Настройка сохранена/);
  expect(calls.commands[1]?.revision).toBe('s-other');
});

test('help uses the actual scoped backend document and renders safe Markdown', async () => {
  const {page, calls} = await cabinet();
  await page.getByTestId('cabinet-tab-help').click();
  await expect.element(page.getByTestId('cabinet-help-text')).toMatchTextContent(/Подключение GitLab/);
  const help = page.getByTestId('cabinet-help-text').element();
  expect(help.querySelector('h1')?.textContent).toBe('Подключение GitLab');
  expect(help.querySelector('strong')?.textContent).toBe('адрес');
  expect(help.querySelectorAll('li')).toHaveLength(2);
  expect(help.querySelector('pre code')?.textContent).toContain('Без секретов');
  expect(help.querySelectorAll('script, img, iframe, a')).toHaveLength(0);
  expect((window as unknown as {cabinetUnsafe?: boolean}).cabinetUnsafe).toBeUndefined();
  expect(calls.docs[0]).toEqual({binding: {endpoint: 'primary', instance_id: 'gitlab'}, doc: 'integration.gitlab:usage', section: 'connection'});
});

test.each([{theme: 'light', width: 760, height: 720}, {theme: 'dark', width: 320, height: 480}])('cabinet has readable contained fields in $theme at $width pixels', async ({theme, width, height}) => {
  await browserPage.viewport(width, height);
  document.documentElement.setAttribute('data-theme', theme);
  const {page} = await cabinet();
  await page.getByTestId('cabinet-url').fill('https://git-with-a-long-server-name.example.ru');
  const box = page.getByTestId('cabinet').element();
  const input = page.getByTestId('cabinet-url').element();
  expect(box.scrollWidth).toBeLessThanOrEqual(box.clientWidth + 1);
  expect(input.getBoundingClientRect().right).toBeLessThanOrEqual(box.getBoundingClientRect().right);
  expect(getComputedStyle(input).fontFamily.toLowerCase()).toContain('commissioner');
  expect(parseFloat(getComputedStyle(input).fontSize)).toBeGreaterThanOrEqual(14);
  await browserPage.screenshot({path: `../../test-results/ui-cabinet/cabinet-${theme}-${width}.png`});
});


test('unsupported credential channel is explicit and never becomes a managed command', async () => {
  const f = fixture();
  f.bridge.credentialCommand = undefined;
  const {page, calls} = await cabinet(f);
  await page.getByTestId('cabinet-url').fill('https://git.example.ru');
  await page.getByTestId('cabinet-token').fill('must-not-fallback');
  await page.getByTestId('cabinet-save-connection').click();
  await expect.element(page.getByTestId('cabinet-connection-error')).toMatchTextContent(/не поддерживает настройку подключения/);
  expect(calls.commands).toEqual([]);
  expect(calls.credentials).toEqual([]);
  await expect.element(page.getByTestId('cabinet-token')).toHaveValue('');
});

test('an unknown settings outcome is not reported as saved', async () => {
  const f = fixture();
  f.bridge.command = async (_ctx, id, input, revision) => {
    f.calls.commands.push({id, input, revision});
    return {operation_id: 'unknown-setting', status: 'unknown', receipt: null, error: null};
  };
  const {page, calls} = await cabinet(f);
  await page.getByTestId('cabinet-tab-settings').click();
  await expect.element(page.getByTestId('cabinet-deadline')).toBeEnabled();
  await page.getByTestId('cabinet-deadline').selectOptions('60');
  await page.getByTestId('cabinet-save-settings').click();
  await expect.element(page.getByTestId('cabinet-settings-error')).toMatchTextContent(/Сохранение не подтверждено/);
  expect(page.getByTestId('cabinet-settings-notice').elements()).toHaveLength(0);
  expect(calls.commands).toHaveLength(1);
});


test.each([{label: 'removed', configured: false, instance_url: null}, {label: 'replaced', configured: true, instance_url: 'https://git.example.ru'}])('refresh invalidates the checked identity after credentials are $label elsewhere', async next => {
  const f = fixture();
  f.state.connection = {configured: true, instance_url: 'https://git.example.ru', resource_revision: 'g1'};
  const {page} = await cabinet(f);
  await page.getByTestId('cabinet-check-connection').click();
  await expect.element(page.getByTestId('cabinet-connection-status')).toMatchTextContent(/Подключено: reviewer/);
  await page.getByTestId('cabinet-refresh-connection').click();
  await expect.element(page.getByTestId('cabinet-refresh-connection')).toBeEnabled();
  await expect.element(page.getByTestId('cabinet-connection-status')).toMatchTextContent(/Подключено: reviewer/);
  f.state.connection = {configured: next.configured, instance_url: next.instance_url, resource_revision: 'g2'};
  await page.getByTestId('cabinet-refresh-connection').click();
  await expect.element(page.getByTestId('cabinet-refresh-connection')).toBeEnabled();
  expect(page.getByTestId('cabinet-connection-status').element().textContent).not.toContain('Подключено:');
  await expect.element(page.getByTestId('cabinet-connection-status')).toHaveTextContent(next.configured ? 'Ключ сохранён. Проверьте подключение.' : 'Ключ доступа не задан.');
});


test.each([
  {code: 'stale_host_epoch', reason: 'Сервер перезапустился.'},
  {code: 'stale_catalog', reason: 'Состав сервера изменился.'},
  {code: 'stale_catalog_revision', reason: 'Состав сервера изменился.'},
])('$code directs the user to the shell refresh before reopening cabinet', async ({code, reason}) => {
  const f = fixture();
  const query = f.bridge.query;
  const docs = f.bridge.docsRead;
  const catalogGet = f.bridge.catalogGet;
  const nativeBridge = productBridge();
  const native = (window as unknown as {__TAURI__: {core: {invoke: (command: string) => Promise<unknown>}}}).__TAURI__.core;
  const invoke = native.invoke;
  native.invoke = async command => {
    if (command === 'ui_query' || command === 'ui_docs_read') throw {code, message: 'private-server-message-secret-canary'};
    return invoke(command);
  };
  let stale = false;
  let oldGeneration = -1;
  f.bridge.query = async (ctx, ...args) => {
    if (!stale) oldGeneration = ctx.generation;
    if (stale && ctx.generation === oldGeneration) return nativeBridge.query(ctx, ...args);
    return query(ctx, ...args);
  };
  f.bridge.docsRead = async (ctx, input) => {
    if (stale && ctx.generation === oldGeneration) return nativeBridge.docsRead(ctx, input);
    return docs(ctx, input);
  };
  f.bridge.catalogGet = async () => ({...await catalogGet(), host_epoch: stale ? 'epoch-2' : 'epoch-1'});
  const {page, calls} = await cabinet(f);
  const guidance = `${reason} Нажмите «Обновить» вверху окна и снова откройте кабинет.`;
  stale = true;
  await page.getByTestId('cabinet-refresh-connection').click();
  await expect.element(page.getByTestId('cabinet-connection-error')).toHaveTextContent(guidance);
  await page.getByTestId('cabinet-refresh-connection').click();
  await expect.element(page.getByTestId('cabinet-connection-error')).toHaveTextContent(guidance);
  await page.getByTestId('cabinet-tab-settings').click();
  await page.getByTestId('cabinet-refresh-settings').click();
  await expect.element(page.getByTestId('cabinet-settings-error')).toHaveTextContent(guidance);
  await page.getByTestId('cabinet-tab-help').click();
  await expect.element(page.getByRole('alert')).toHaveTextContent(guidance);
  expect(page.getByTestId('cabinet').element().textContent).not.toContain('private-server-message-secret-canary');
  expect(calls.catalogs).toBe(1);
  expect(calls.credentials).toEqual([]);
  expect(calls.commands).toEqual([]);
  await page.getByTestId('ui-catalog-refresh').click();
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('Старый черновик');
  expect(page.getByTestId('cabinet').elements()).toHaveLength(0);
  await page.getByTestId('ui-navigation-cabinet').click();
  await expect.element(page.getByTestId('cabinet-token')).toBeEnabled();
  expect(page.getByTestId('cabinet-connection-error').elements()).toHaveLength(0);
  await page.getByTestId('cabinet-tab-settings').click();
  await expect.element(page.getByTestId('cabinet-deadline')).toBeEnabled();
  expect(page.getByTestId('cabinet-settings-error').elements()).toHaveLength(0);
  await page.getByTestId('cabinet-tab-help').click();
  await expect.element(page.getByTestId('cabinet-help-text')).toBeVisible();
  expect(page.getByRole('alert').elements()).toHaveLength(0);
  expect(calls.catalogs).toBe(2);
});

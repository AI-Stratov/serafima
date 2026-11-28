import {expect, test} from 'vitest';
import {render} from 'vitest-browser-vue';
import type {UiBridge, UiCommandStatus} from '@serafima/ui-sdk';
import {backendSurface, defaultProfile, makeCatalog} from './fixtures';
import {fakeBridge, type FakeBridgeCalls} from './browser-fixtures';
import Shell from '../../front/src/shell/Shell.vue';
import {parseClientProfile, type ClientProfile} from '../../front/src/shell/registry';
import productProfile from '../../front/src/shell/product-profile.json';

const uiTextScProfile = (): ClientProfile => parseClientProfile(productProfile);

const uiBaseProfile = (): ClientProfile =>
  parseClientProfile({
    version: 1,
    client_instances: [
      {instance_id: 'fixture_a', module_id: 'conversation-fixture-ui', config: {}, bindings: {primary: {endpoint: 'primary', instance_id: 'ui_fixtures'}}},
      {instance_id: 'formatter_a', module_id: 'formatter-ui', config: {}, bindings: {primary: {endpoint: 'primary', instance_id: 'formatter_a'}}},
    ],
    windows: [{window_id: 'main', root_surface: {owner: {source: 'client', instance_id: 'fixture_a'}, kind: 'surface', local_id: 'progress_surface'}}],
    roles: [],
    selections: [],
  });

test('a client-only shell mounts its real module with offline native state and no catalog request', async () => {
  const calls: string[] = [];
  const profile = parseClientProfile({version: 1, client_instances: [{instance_id: 'local', module_id: 'assistant-ui', config: {}, bindings: {}}], windows: [{window_id: 'main', root_surface: {owner: {source: 'client', instance_id: 'local'}, kind: 'surface', local_id: 'assistant_panel'}}], roles: [], selections: []});
  const bridge = fakeBridge({queries: [], commands: [], docs: []}, {catalog: makeCatalog()});
  bridge.catalogGet = async () => { calls.push('catalog'); throw new Error('Connection refused'); };
  (window as unknown as {__TAURI__?: unknown}).__TAURI__ = {
    core: {invoke: async (command: string) => {
      calls.push(command);
      if (command === 'ui_text_snapshot') return {cursor: 0, connected: false, hello: null, commands: [{local_id: 'durable-local', local_seq: 1, server_id: 'offline', mutation: {op: 'submit', conversation_id: 'a', input_id: 'i1', text: 'Сохранённое сообщение'}, state: 'pending', receipt: null, error: null}]};
      throw new Error(`unexpected offline operation ${command}`);
    }},
    event: {listen: async () => () => {}},
  };
  try {
    const page = await render(Shell, {props: {bridge, profile}});
    await expect.element(page.getByTestId('assistant-panel')).toBeInTheDocument();
    await expect.element(page.getByTestId('assistant-offline-queue')).toHaveTextContent('Сохранено сообщений: 1. Они отправятся после подключения.');
    await expect.element(page.getByTestId('assistant-connection')).toHaveTextContent('Нет связи');
    expect(calls).toEqual(['ui_text_snapshot']);
    expect(document.querySelector('[data-testid="ui-unavailable"]')).toBeNull();
  } finally {
    delete (window as unknown as {__TAURI__?: unknown}).__TAURI__;
  }
});

test('ui-text-sc composition boots through the normal entry and runs the fixture module query', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  const catalog = makeCatalog({instanceIds: ['ui_fixtures', 'formatter_a']});
  const bridge: UiBridge = fakeBridge(calls, {catalog, query: {rows: [{id: 'g1', title: 'Этап 1', status: 'pending'}]}});
  const page = await render(Shell, {props: {bridge}});
  await expect.element(page.getByTestId('progress-sidebar-items')).toBeInTheDocument();
  await expect.element(page.getByText('Прогресс')).toBeInTheDocument();
  await expect.poll(async () => page.getByTestId('progress-sidebar-items').elements()[0]?.textContent).toContain('Этап 1');
  await expect.poll(async () => calls.queries.length).toBe(1);
  expect(calls.queries[0]?.queryId).toBe('progress');
});

test('ui-base composition boots through the normal entry and runs the formatter command', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  const catalog = makeCatalog({instanceIds: ['formatter_a', 'ui_fixtures']});
  const status: UiCommandStatus = {operation_id: 'op-1', status: 'known', receipt: {request_id: 'req-1', command_id: 'set_case', input: {case: 'upper'}, before_revision: 'r-1', resource_revision: 'r-2', changed: true, result: {case: 'upper'}}, error: null};
  const bridge: UiBridge = fakeBridge(calls, {catalog, query: {case: 'upper', resource_revision: 'r-1'}, commandStatus: status});
  const openSurfaceHandlers: Array<(event: {payload: unknown}) => void> = [];
  (window as unknown as {__TAURI__?: unknown}).__TAURI__ = {
    core: {invoke: () => Promise.reject(new Error('invoke не используется этим тестом'))},
    event: {listen: (_event: string, handler: (event: {payload: unknown}) => void) => {
      openSurfaceHandlers.push(handler);
      return Promise.resolve(() => undefined);
    }},
  };
  const page = await render(Shell, {props: {bridge, profile: uiBaseProfile()}});
  const openSurface = (localId: string, instanceId: string): void => {
    for (const handler of openSurfaceHandlers) {
      handler({payload: {surface: {owner: {source: 'client', instance_id: instanceId}, kind: 'surface', local_id: localId}, context: {}}});
    }
  };

  await expect.poll(async () => openSurfaceHandlers.length).toBe(1);
  openSurface('case_form', 'formatter_a');
  await expect.element(page.getByTestId('formatter-form')).toBeInTheDocument();
  await page.getByText('Сохранить кейс').click();
  await expect.poll(async () => calls.commands.length).toBe(1);
  expect(calls.commands[0]?.commandId).toBe('set_case');
  expect(calls.commands[0]?.input).toEqual({case: 'upper'});
  expect(calls.commands[0]?.revision).toBe('r-1');
  expect(calls.commands[0]?.binding).toBe('formatter_a');
  await expect.element(page.getByText('Кейс сохранён')).toBeInTheDocument();
});


test('normal shell entry mounts a backend surface and its help document', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  const catalog = makeCatalog({
    instanceIds: ['backend-main'],
    declarations: [backendSurface('main', {
      title: 'Справка', presentation: 'route', context_contract: 'ui.empty.v1',
      content: {type: 'action', title: 'Открыть', activate: {type: 'navigate', surface_ref: {kind: 'surface', local_id: 'main'}}},
      help_ref: {kind: 'self.docs', local_id: 'usage', section_id: 'case'},
    })],
    kCatalog: {documents: [{doc_id: 'backend-main:usage', doc_revision: 'r1', instance_ids: ['backend-main'], title: 'Справка'} as never]},
  });
  const bridge = fakeBridge(calls, {catalog, doc: {text: 'Как изменить регистр'}});
  const page = await render(Shell, {props: {bridge, profile: defaultProfile()}});
  await expect.poll(() => ({body: document.body.innerText, docs: calls.docs}), {timeout: 2000}).toEqual(expect.objectContaining({body: expect.stringContaining('Как изменить регистр')}));
  expect(calls.docs).toHaveLength(1);
  expect(calls.docs[0]?.section_id).toBe('case');
});

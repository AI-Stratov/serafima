import {expect, test} from 'vitest';
import {render} from 'vitest-browser-vue';
import {parseUiCatalog, type JsonObject, type UiCatalogDeclaration, type UiHelpRef} from '@serafima/ui-sdk';
import {applyComposition, createCompositionRuntime} from '../../front/src/shell/composition';
import {defaultProfile, makeRegistry} from './fixtures';
import {createNavigation} from '../../front/src/shell/navigation';
import type {ShellMountOptions} from '../../front/src/shell/mount';
import {mountSurface} from './browser-fixtures';
import {productDesign} from '../../front/src/shell/design';
import {attachNative, drainNative, nativeBridge} from './native-bridge';

const SERVER_ID = 'ui-gw-local';

const viewRefSurface = (instanceId: string, localId: string, helpRef: UiHelpRef | null = null): UiCatalogDeclaration => ({
  owner_instance_id: instanceId,
  kind: 'ui.surface',
  local_id: localId,
  payload: {title: 'Формат текста', presentation: 'route', context_contract: 'ui.empty.v1', content: {type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'settings'}}, help_ref: helpRef} as unknown as UiCatalogDeclaration['payload'],
});

async function mountedEnv(windowId: string, surfaceLocalId: string, options: {bridge?: ShellMountOptions['bridge']; extra?: readonly UiCatalogDeclaration[]; helpRef?: UiHelpRef | null} = {}): Promise<{env: ShellMountOptions; revision: string}> {
  const session = await attachNative(windowId);
  const catalog = parseUiCatalog({...session.catalog, declarations: [...session.catalog.declarations, viewRefSurface(windowId, surfaceLocalId, options.helpRef ?? null), ...(options.extra ?? [])]});
  const profile = defaultProfile();
  const runtime = createCompositionRuntime({catalogToken: session.catalog.catalog_revision, design: productDesign()});
  await applyComposition(runtime, makeRegistry([], profile), profile, catalog);
  const bridge = options.bridge ?? session.bridge;
  const navigation = createNavigation(runtime, 'main', bridge, () => {});
  return {env: {runtime, windowId: 'main', bridge, navigation}, revision: session.catalog.catalog_revision};
}


function observingBridge(inner: ShellMountOptions['bridge'], calls: {queries: string[]; commands: string[]; docs: string[]}, delayMs: number = 0): ShellMountOptions['bridge'] {
  const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
  return {
    ...inner,
    query: async (ctx, queryId, input) => {
      calls.queries.push(queryId);
      await sleep(delayMs);
      return inner.query(ctx, queryId, input);
    },
    command: async (ctx, commandId, input, revision) => {
      calls.commands.push(commandId);
      await sleep(delayMs);
      return inner.command(ctx, commandId, input, revision);
    },
    docsRead: async (ctx, input) => {
      calls.docs.push(input.doc_id);
      await sleep(delayMs);
      return inner.docsRead(ctx, input);
    },
  };
}

const backendCtx = (instanceId: string, catalogToken: string): JsonObject => ({
  owner: {source: 'backend', server_id: SERVER_ID, instance_id: instanceId},
  binding: {endpoint: 'primary', instance_id: instanceId},
  catalog_token: catalogToken,
});

test('mounted form reads settings, saves upper and the value survives reload', async ({}) => {
  const {env} = await mountedEnv('formatter_a', 'case_form_a');
  const page = await render(mountSurface(env, 'case_form_a'));
  await expect.element(page.getByText('Формат текста')).toBeInTheDocument();
  const select = page.getByRole('combobox');
  await expect.element(select).toBeInTheDocument();
  await select.selectOptions('upper');
  await page.getByRole('button', {name: 'Сохранить'}).click();
  page.unmount();

  const reloaded = await mountedEnv('formatter_a', 'case_form_a');
  const page2 = await render(mountSurface(reloaded.env, 'case_form_a'));
  await expect.element(page2.getByText('Формат текста')).toBeInTheDocument();
  await expect.element(page2.getByRole('combobox')).toHaveValue('upper');
  page2.unmount();
});

test('S1 negative: wrong owner is rejected, stale resource revision is blocked with server code', async ({}) => {
  const {env, revision} = await mountedEnv('formatter_a', 'case_form_a');
  await render(mountSurface(env, 'case_form_a'));

  await expect(env.bridge.command(
    {owner: {source: 'backend', server_id: SERVER_ID, instance_id: 'formatter_b'}, binding: {endpoint: 'primary', instance_id: 'formatter_a'}, window_id: 'main', surface_ref: {owner: {source: 'backend', server_id: SERVER_ID, instance_id: 'formatter_b'}, kind: 'surface', local_id: 'case_form_a'}, placement_ref: null, scope_key: 's1', context_contract: 'ui.empty.v1', generation: 1, catalog_token: revision},
    'set_case',
    {case: 'upper'},
    's1',
  )).rejects.toThrow(/wrong_binding|wrong_owner/);


  const blocked = await env.bridge.command(backendCtx('formatter_a', revision) as never, 'set_case', {case: 'upper'}, 's1');
  expect(blocked.status).toBe('blocked');
  expect(String(blocked.error ?? '')).toContain('stale_revision');
});

test('S3 bridge: unknown command, command_status unknown_operation, draft roundtrip', async ({}) => {
  const {env, revision} = await mountedEnv('formatter_a', 'case_form_a');
  const ctx = backendCtx('formatter_a', revision) as never;

  await expect(env.bridge.command(ctx, 'missing_command', {case: 'upper'}, 's1')).rejects.toThrow(/unknown_command/);

  await expect(env.bridge.commandStatus(ctx, 'op-does-not-exist')).rejects.toThrow(/unknown_operation/);

  const key = {
    surface: {kind: 'form', local_id: 'case_form_a'},
    context_contract: 'ctx.v1',
    scope_key: 's1',
  } as never;
  await env.bridge.draftSave(ctx, key, {case: 'upper'} as never);
  await expect(env.bridge.draftRead(ctx, key)).resolves.toEqual({case: 'upper'});

  const drained = await drainNative('catalog', 0, 10);
  expect(Array.isArray(drained.events)).toBe(true);
  expect(drained.cursor).toBeGreaterThanOrEqual(0);
});

test('S4 cleanup: draft delete clears the draft, command_status stays readable', async ({}) => {
  const {env, revision} = await mountedEnv('formatter_a', 'case_form_a');
  const ctx = backendCtx('formatter_a', revision) as never;
  const key = {
    surface: {kind: 'form', local_id: 'case_form_a'},
    context_contract: 'ctx.v1',
    scope_key: 's4',
  } as never;

  await env.bridge.draftSave(ctx, key, {case: 'lower'} as never);
  await expect(env.bridge.draftRead(ctx, key)).resolves.toEqual({case: 'lower'});
  await env.bridge.draftDelete(ctx, key);
  await expect(env.bridge.draftRead(ctx, key)).resolves.toBeNull();

  const settings = (await env.bridge.query(ctx, 'settings', {})) as {resource_revision: string};
  const status = await env.bridge.command(ctx, 'set_case', {case: 'upper'}, settings.resource_revision);
  expect(['known', 'blocked']).toContain(status.status);
  const later = await env.bridge.commandStatus(ctx, status.operation_id);
  expect(later.operation_id).toBe(status.operation_id);
});

test('formatter_b instance works against the same stack', async ({}) => {
  const {env} = await mountedEnv('formatter_b', 'case_form_b');
  const page = await render(mountSurface(env, 'case_form_b'));
  await expect.element(page.getByText('Формат текста')).toBeInTheDocument();
  await page.getByRole('combobox').selectOptions('lower');
  await page.getByRole('button', {name: 'Сохранить'}).click();
  page.unmount();
  const reloaded = await mountedEnv('formatter_b', 'case_form_b');
  const page2 = await render(mountSurface(reloaded.env, 'case_form_b'));
  await expect.element(page2.getByRole('combobox')).toHaveValue('lower');
  page2.unmount();
});

test('A03 mounted renderer: form with action and help, list with settled rows and stable row keys', async ({}) => {
  const writer = await mountedEnv('formatter_a', 'case_form_a');
  const writerCtx = backendCtx('formatter_a', writer.revision) as never;
  const commit = async (value: string) => {
    const settings = (await writer.env.bridge.query(writerCtx, 'settings', {})) as {resource_revision: string};
    const status = await writer.env.bridge.command(writerCtx, 'set_case', {case: value}, settings.resource_revision);
    expect(status.status).toBe('known');
    expect((status.receipt as {resource_revision?: string} | null)?.resource_revision ?? '').toBeTruthy();
  };
  await commit('upper');
  await commit('lower');

  const formPage = await render(mountSurface(writer.env, 'case_form_a'));
  await expect.element(formPage.getByRole('button', {name: 'Сохранить'})).toBeInTheDocument();
  formPage.unmount();

  const session = await attachNative('formatter_a');
  const historySurface = session.catalog.declarations.find(item => item.owner_instance_id === 'formatter_a' && item.kind === 'ui.surface' && item.local_id === 'case_history');
  expect(historySurface, 'плагин formatter_a обязан объявить поверхность case_history с ui.query history_list').toBeDefined();

  const calls = {queries: [] as string[], commands: [] as string[], docs: [] as string[]};
  const listEnv = await mountedEnv('formatter_a', 'case_form_a', {bridge: observingBridge(nativeBridge(), calls)});
  const listPage = await render(mountSurface(listEnv.env, 'case_history'));
  const cells = () => listPage.getByRole('cell').elements().map(el => (el.textContent ?? '').trim());
  await expect.poll(() => cells().filter(value => value === 'upper' || value === 'lower').length, {timeout: 10000}).toBeGreaterThanOrEqual(2);
  expect(listPage.getByRole('alert').elements()).toHaveLength(0);
  expect(calls.queries).toEqual(['history_list']);
  const keysFirst = cells();
  listPage.unmount();

  const listEnv2 = await mountedEnv('formatter_a', 'case_form_a');
  const listPage2 = await render(mountSurface(listEnv2.env, 'case_history'));
  const cells2 = () => listPage2.getByRole('cell').elements().map(el => (el.textContent ?? '').trim());

  await expect.poll(() => cells2().filter(value => value === 'upper' || value === 'lower').length, {timeout: 10000}).toBeGreaterThanOrEqual(2);
  const keysSecond = cells2();
  expect(keysSecond).toEqual(keysFirst);
  listPage2.unmount();
});

test('S1 mounted list action: action after reorder addresses its own row id', async ({}) => {
  const actionList = (instanceId: string, localId: string): UiCatalogDeclaration => ({
    owner_instance_id: instanceId,
    kind: 'ui.surface',
    local_id: localId,
    payload: {
      title: 'История регистра',
      presentation: 'route',
      context_contract: 'ui.empty.v1',
      content: {
        type: 'list',
        title: 'История регистра',
        query_id: 'history_list',
        rows_field: 'changes',
        row_key_field: 'request_id',
        columns: [{field: 'request_id', title: 'Запрос', format: 'text'}, {field: 'case', title: 'Регистр', format: 'text'}],
        actions: [{local_id: 'repeat', title: 'Повторить', activate: {type: 'command', command_ref: {kind: 'command', local_id: 'set_case'}, inputs: {request_id: {source: 'row', path: ['request_id']}}}}],
      },
      help_ref: null,
    } as unknown as UiCatalogDeclaration['payload'],
  });

  const inner = nativeBridge();
  let reversed = false;
  let rows: ReadonlyArray<{request_id: string}> = [];
  const recorded: {commandId: string; input: unknown; status: string | null; receipt: unknown}[] = [];
  const bridge: ShellMountOptions['bridge'] = {
    ...inner,
    query: async (ctx, queryId, input) => {
      const result = await inner.query(ctx, queryId, input);
      const changes = (result as {changes?: unknown}).changes;
      if (queryId === 'history_list' && Array.isArray(changes)) {
        rows = changes as ReadonlyArray<{request_id: string}>;
        if (reversed) {
          return {...(result as object), changes: [...rows].reverse()} as typeof result;
        }
      }
      return result;
    },
    command: async (ctx, commandId, input, revision) => {
      try {
        const status = await inner.command(ctx, commandId, input, revision);
        recorded.push({commandId, input, status: status.status, receipt: status.receipt});
        return status;
      } catch (error) {
        recorded.push({commandId, input, status: null, receipt: null});
        throw error;
      }
    },
  };

  const writer = await mountedEnv('formatter_a', 'case_form_a', {bridge});
  const writerCtx = backendCtx('formatter_a', writer.revision) as never;
  const settings = (await writer.env.bridge.query(writerCtx, 'settings', {})) as {resource_revision: string};
  const commit = await writer.env.bridge.command(writerCtx, 'set_case', {case: 'upper'}, settings.resource_revision);
  const writerCommit = recorded[recorded.length - 1];
  expect(writerCommit?.commandId).toBe('set_case');
  expect(writerCommit?.status ?? commit.status, 'писательский commit обязан быть известным, с квитанцией ресурса').toBe('known');
  expect((writerCommit?.receipt as {resource_revision?: string} | null)?.resource_revision ?? '').toBeTruthy();

  const mount = () => mountedEnv('formatter_a', 'case_form_a', {bridge, extra: [actionList('formatter_a', 'case_history_action')]});
  const page1 = await render(mountSurface((await mount()).env, 'case_history_action'));
  await expect.poll(() => rows.length, {timeout: 10000}).toBeGreaterThanOrEqual(2);
  const target = rows[0];
  const beforeClick = recorded.length;
  await page1.getByRole('row').filter({hasText: target?.request_id ?? ''}).getByRole('button', {name: 'Повторить'}).click();
  await expect.poll(() => recorded.length, {timeout: 5000}).toBeGreaterThan(beforeClick);
  const firstClick = recorded[recorded.length - 1];
  expect(firstClick?.commandId).toBe('set_case');
  expect(firstClick?.input).toEqual({request_id: target?.request_id});
  page1.unmount();

  reversed = true;
  const page2 = await render(mountSurface((await mount()).env, 'case_history_action'));
  await expect.poll(() => rows.length, {timeout: 10000}).toBeGreaterThanOrEqual(2);
  const movedRow = page2.getByRole('row').nth(1);
  await expect.element(movedRow).toBeVisible();
  expect(movedRow.elements()[0]?.textContent ?? '').not.toContain(target?.request_id ?? '');
  const beforeClick2 = recorded.length;
  await page2.getByRole('row').filter({hasText: target?.request_id ?? ''}).getByRole('button', {name: 'Повторить'}).click();
  await expect.poll(() => recorded.length, {timeout: 5000}).toBeGreaterThan(beforeClick2);
  const secondClick = recorded[recorded.length - 1];
  expect(secondClick?.commandId).toBe('set_case');
  expect(secondClick?.input).toEqual({request_id: target?.request_id});
  page2.unmount();
});

test('A03 mounted help: self.docs section renders through docs_read with scoped doc_id', async ({}) => {
  const calls = {queries: [] as string[], commands: [] as string[], docs: [] as string[]};
  const {env} = await mountedEnv('formatter_a', 'case_form_a', {
    bridge: observingBridge(nativeBridge(), calls),
    helpRef: {kind: 'self.docs', local_id: 'usage', section_id: 'case'},
  });
  const page = await render(mountSurface(env, 'case_form_a'));
  await expect.element(page.getByText(/Формат текста/)).toBeInTheDocument();
  expect(calls.docs).toEqual(['example.text.formatter:usage']);
  page.unmount();
});

test('A04 stale mount: disposed mount does not paint the new DOM and the bridge goes silent', async ({}) => {
  const calls = {queries: [] as string[], commands: [] as string[], docs: [] as string[]};
  const {env} = await mountedEnv('formatter_a', 'case_form_a', {bridge: observingBridge(nativeBridge(), calls, 600)});

  const pageA = await render(mountSurface(env, 'case_form_a'));
  pageA.unmount();

  const pageB = await render(mountSurface(env, 'case_form_a'));
  await expect.element(pageB.getByRole('combobox')).toBeVisible();
  await expect.poll(() => (pageB.getByRole('combobox').element() as HTMLSelectElement).value, {timeout: 5000}).toBeTruthy();
  const before = (pageB.getByRole('combobox').element() as HTMLSelectElement).value;
  await new Promise(resolve => setTimeout(resolve, 1500));
  const after = (pageB.getByRole('combobox').element() as HTMLSelectElement).value;
  expect(after).toBe(before);

  const countsAtDispose = {queries: calls.queries.length, commands: calls.commands.length, docs: calls.docs.length};
  await new Promise(resolve => setTimeout(resolve, 1000));
  expect(calls.queries.length).toBe(countsAtDispose.queries);
  expect(calls.commands.length).toBe(countsAtDispose.commands);
  expect(calls.commands.length).toBe(0);

  const baseline = await drainNative('catalog', 0, 50);
  await new Promise(resolve => setTimeout(resolve, 1000));
  const later = await drainNative('catalog', baseline.cursor, 50);
  expect(later.events).toEqual([]);
  pageB.unmount();
});

test('S2 stale mount: catalog epoch after dispose keeps the disposed mount silent and a fresh mount takes the epoch', async ({}) => {
  const calls = {queries: [] as string[], commands: [] as string[], docs: [] as string[]};
  const {env} = await mountedEnv('formatter_a', 'case_form_a', {bridge: observingBridge(nativeBridge(), calls)});
  const page = await render(mountSurface(env, 'case_form_a'));
  await expect.element(page.getByRole('combobox')).toBeVisible();
  page.unmount();

  const frozen = {queries: calls.queries.length, commands: calls.commands.length, docs: calls.docs.length};

  const epoch = await mountedEnv('formatter_a', 'case_form_a');
  const epochCtx = backendCtx('formatter_a', epoch.revision) as never;
  const settings = (await epoch.env.bridge.query(epochCtx, 'settings', {})) as {resource_revision: string; case: string};
  const status = await epoch.env.bridge.command(epochCtx, 'set_case', {case: settings.case === 'lower' ? 'upper' : 'lower'}, settings.resource_revision);
  const receipt = status.receipt as {resource_revision?: string} | null;
  expect(status.status).toBe('known');
  expect(receipt?.resource_revision ?? '').not.toBe(settings.resource_revision);

  await new Promise(resolve => setTimeout(resolve, 1500));
  expect(calls.queries.length).toBe(frozen.queries);
  expect(calls.commands.length).toBe(frozen.commands);
  expect(calls.docs.length).toBe(frozen.docs);

  const fresh = await mountedEnv('formatter_a', 'case_form_a');
  const freshPage = await render(mountSurface(fresh.env, 'case_form_a'));
  await expect.poll(() => (freshPage.getByRole('combobox').element() as HTMLSelectElement | null)?.value ?? '', {timeout: 10000}).not.toBe(settings.case);
  freshPage.unmount();
});

test('S5 mounted fallback: missing custom export renders declared fallback and formatter keeps serving', async ({}) => {
  const fallbackSurface = (instanceId: string, localId: string, withFallback: boolean): UiCatalogDeclaration => ({
    owner_instance_id: instanceId,
    kind: 'ui.surface',
    local_id: localId,
    payload: {
      title: 'Формат текста',
      presentation: 'route',
      context_contract: 'ui.empty.v1',
      content: {
        type: 'component',
        module_id: 'formatter-ui',
        export_id: 'MissingExport',
        props_contract: 'ui.empty.v1',
        fallback: withFallback ? {type: 'action', title: 'Сохранить', activate: {type: 'command', command_ref: {kind: 'command', local_id: 'set_case'}, inputs: {case: {source: 'form', path: ['case']}}}} : null,
      },
      help_ref: null,
    } as unknown as UiCatalogDeclaration['payload'],
  });

  const inner = nativeBridge();
  const recorded: {commandId: string; input: unknown; status: string | null; receipt: unknown}[] = [];
  const bridge: ShellMountOptions['bridge'] = {
    ...inner,
    command: async (ctx, commandId, input, revision) => {
      try {
        const status = await inner.command(ctx, commandId, input, revision);
        recorded.push({commandId, input, status: status.status, receipt: status.receipt});
        return status;
      } catch (error) {
        recorded.push({commandId, input, status: null, receipt: null});
        throw error;
      }
    },
  };

  const {env, revision} = await mountedEnv('formatter_a', 'case_form_a', {bridge, extra: [fallbackSurface('formatter_a', 'case_fallback', true)]});
  const page = await render(mountSurface(env, 'case_fallback', {case: 'upper'}));
  await expect.element(page.getByRole('button', {name: 'Сохранить'})).toBeVisible();
  expect(page.getByRole('alert').elements()).toHaveLength(0);
  expect(recorded).toHaveLength(0);

  const ctx = backendCtx('formatter_a', revision) as never;
  const history = await bridge.query(ctx, 'history_list', {}) as {changes?: unknown};
  expect(Array.isArray(history.changes)).toBe(true);

  await page.getByRole('button', {name: 'Сохранить'}).click();
  await expect.poll(() => recorded.length, {timeout: 5000}).toBe(1);
  const click = recorded[0];
  expect(click?.commandId).toBe('set_case');
  expect(click?.input).toEqual({case: 'upper'});
  page.unmount();

  const bare = await mountedEnv('formatter_a', 'case_form_a', {extra: [fallbackSurface('formatter_a', 'case_fallback_bare', false)]});
  const barePage = await render(mountSurface(bare.env, 'case_fallback_bare'));
  await expect.element(barePage.getByTestId('ui-unavailable')).toBeVisible();
  barePage.unmount();
});

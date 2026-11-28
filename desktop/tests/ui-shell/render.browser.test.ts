import {expect, test} from 'vitest';
import {render} from 'vitest-browser-vue';
import {EMPTY, backendPlacement, backendSurface, makeModule} from './fixtures';
import {makeEnv, mountSurface, type FakeBridgeCalls} from './browser-fixtures';

const roles = [{role: 'body', providers: [{source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}]}];
const surfacePayload = (content: unknown, helpRef: unknown = null) => ({title: 'T', presentation: 'route', context_contract: 'ui.empty.v1', content, help_ref: helpRef});
const listContent = {
  type: 'list',
  title: 'Задачи',
  query_id: 'tasks',
  rows_field: 'items',
  row_key_field: 'id',
  columns: [{field: 'title', title: 'Название', format: 'text'}, {field: 'done', title: 'Готово', format: 'boolean'}],
  actions: [{local_id: 'close', title: 'Закрыть', activate: {type: 'command', command_ref: {kind: 'command', local_id: 'close_task'}, inputs: {id: {source: 'row', path: ['id']}}}}],
};

test('list runs one query, keys rows by row_key_field and runs row actions', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  const {env} = await makeEnv({
    calls,
    responses: {query: {items: [{id: 'b', title: 'Вторая', done: true}, {id: 'a', title: 'Первая', done: false}]}},
    declarations: [backendSurface('main', surfacePayload(listContent))],
  });
  const page = await render(mountSurface(env, 'main'));
  await expect.poll(async () => calls.queries.length).toBe(1);
  await expect.element(page.getByText('Первая')).toBeInTheDocument();
  await page.getByRole('button', {name: 'Закрыть'}).first().click();
  await expect.poll(async () => calls.commands.length).toBe(1);
  expect(calls.commands[0]?.input).toEqual({id: 'b'});
  expect(calls.commands[0]?.commandId).toBe('close_task');
});

test('action with an invalid binding is rejected without a native write', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  const broken = {...listContent, actions: [{local_id: 'close', title: 'Закрыть', activate: {type: 'command', command_ref: {kind: 'command', local_id: 'close_task'}, inputs: {id: {source: 'row', path: ['missing']}}}}]};
  const {env} = await makeEnv({
    calls,
    responses: {query: {items: [{id: 'a', title: 'Первая', done: false}]}},
    declarations: [backendSurface('main', surfacePayload(broken))],
  });
  const page = await render(mountSurface(env, 'main'));
  await expect.element(page.getByText('Первая')).toBeInTheDocument();
  await page.getByText('Закрыть').click();
  await new Promise(resolve => setTimeout(resolve, 50));
  expect(calls.commands).toHaveLength(0);
  await expect.element(page.getByText('action inputs cannot be resolved')).toBeInTheDocument();
});

test('form.v0 view loads values, saves through the command and updates the revision', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  const view = {
    payload: {
      title: 'Формат текста',
      renderer: 'form.v0',
      query: {contract: 'settings.read'},
      fields: [{id: 'case', label: 'Регистр', type: 'select', options: [{value: 'upper', label: 'Верхний'}, {value: 'lower', label: 'Нижний'}]}],
      actions: [{id: 'save', title: 'Сохранить', command_ref: {kind: 'command', local_id: 'set_case'}, input_fields: ['case']}],
      revision_field: 'resource_revision',
    },
  };
  const {env} = await makeEnv({
    calls,
    responses: {query: {case: 'upper', resource_revision: 'r-1'}},
    views: [{instance_id: 'backend-main', local_id: 'case', payload: view.payload}],
    declarations: [backendSurface('main', surfacePayload({type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'case'}}))],
  });
  const page = await render(mountSurface(env, 'main'));
  await expect.element(page.getByText('Формат текста')).toBeInTheDocument();
  await expect.poll(async () => calls.queries.length).toBe(1);
  await page.getByText('Сохранить').click();
  await expect.poll(async () => calls.commands.length).toBe(1);
  expect(calls.commands[0]?.input).toEqual({case: 'upper'});
  expect(calls.commands[0]?.revision).toBe('r-1');
});

test('help_ref reads the self.docs section', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  const {env} = await makeEnv({
    calls,
    declarations: [backendSurface('main', surfacePayload({type: 'action', title: 'Кнопка', activate: {type: 'navigate', surface_ref: {kind: 'surface', local_id: 'x'}}}, {kind: 'self.docs', local_id: 'usage', section_id: 'case'}))],
  });
  const page = await render(mountSurface(env, 'main'));
  await expect.element(page.getByText('Как пользоваться')).toBeInTheDocument();
  expect(calls.docs[0]?.doc_id).toBe('usage');
  expect(calls.docs[0]?.section_id).toBe('case');
});

test('navigate action opens the surface through shell navigation', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  const routes: string[] = [];
  const {env} = await makeEnv({
    calls,
    onRoute: route => routes.push(route.localId),
    declarations: [
      backendSurface('main', surfacePayload({type: 'action', title: 'К настройкам', activate: {type: 'navigate', surface_ref: {kind: 'surface', local_id: 'settings'}}})),
      backendSurface('settings', surfacePayload({type: 'action', title: 'Здесь', activate: {type: 'navigate', surface_ref: {kind: 'surface', local_id: 'settings'}}})),
    ],
  });
  const page = await render(mountSurface(env, 'main'));
  await page.getByText('К настройкам').click();
  await expect.poll(async () => routes.length).toBe(1);
  expect(routes[0]).toBe('settings');
});


test('form controls wait for the initial resource snapshot before allowing edits', async () => {
  const calls: FakeBridgeCalls = {queries: [], commands: [], docs: []};
  let release!: (value: {case: string; resource_revision: string}) => void;
  const held = new Promise<{case: string; resource_revision: string}>(resolve => {release = resolve;});
  const payload = {
    title: 'Формат текста', renderer: 'form.v0', query: {id: 'settings'},
    fields: [{id: 'case', label: 'Регистр', type: 'select', options: [{value: 'upper', label: 'Верхний'}, {value: 'lower', label: 'Нижний'}]}],
    actions: [{id: 'save', title: 'Сохранить', command_ref: {kind: 'command', local_id: 'set_case'}, input_fields: ['case']}],
    revision_field: 'resource_revision',
  };
  const {env} = await makeEnv({calls, views: [{instance_id: 'backend-main', local_id: 'case', payload}], declarations: [backendSurface('main', surfacePayload({type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'case'}}))]});
  env.bridge.query = async (_ctx, queryId, input) => {calls.queries.push({queryId, input}); return held;};
  const page = await render(mountSurface(env, 'main'));
  try {
    await expect.poll(() => calls.queries.length).toBe(1);
    expect((page.getByRole('combobox').element() as HTMLSelectElement).disabled).toBe(true);
    expect((page.getByRole('button', {name: 'Сохранить'}).element() as HTMLButtonElement).disabled).toBe(true);
    release({case: 'upper', resource_revision: 'r-1'});
    await expect.element(page.getByRole('combobox')).toBeEnabled();
    await page.getByRole('combobox').selectOptions('lower');
    await page.getByRole('button', {name: 'Сохранить'}).click();
    await expect.poll(() => calls.commands.length).toBe(1);
    expect(calls.commands[0]?.input).toEqual({case: 'lower'});
    expect(calls.commands[0]?.revision).toBe('r-1');
  } finally {
    release({case: 'upper', resource_revision: 'r-1'});
    page.unmount();
  }
});

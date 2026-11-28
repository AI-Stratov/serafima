import {afterEach, expect, test} from 'vitest';
import {commands, page as browserPage} from 'vitest/browser';
import '../../front/src/shell/appearance';
import {render} from 'vitest-browser-vue';
import {defineComponent, h, provide} from 'vue';
import {createMountScope, createUiPluginContext, UI_CONTEXT_KEY, UiSdkError, type UiCapturedMount} from '@serafima/ui-sdk';
import {productDesign} from '../../front/src/shell/design';
import AssistantPanel from '../../../plugins/assistant/frontend/src/AssistantPanel.vue';
import type {AssistantDrafts, AssistantTextClient, TextEntry, TextEvent, TextHistoryPage, TextOutboxCommand, TextSnapshot} from '../../../plugins/assistant/frontend/src/text';

const MOUNT_OWNER = {source: 'client', instance_id: 'assistant_a'} as const;
const MOUNT: UiCapturedMount = {
  owner: MOUNT_OWNER,
  window_id: 'main',
  surface_ref: {owner: MOUNT_OWNER, kind: 'surface', local_id: 'assistant_panel'},
  scope_key: 'panel-browser',
  placement_ref: null,
  context_contract: 'ui.empty.v1',
  generation: 1,
};

const wireEntry: TextEntry = {
  conversation_id: 'a',
  turn_id: 'a1',
  accepted_seq: 1,
  execution_seq: 1,
  state: 'answered',
  cancel_requested: false,
  trigger: {kind: 'user_input', input_id: 'in-1', text: 'Задача a1.'},
  reply: {reply_id: 'reply-a1', text: 'Ответ на a1.', handoff: 'accepted'},
  error: null,
};

function stubClient(entry: TextEntry): AssistantTextClient {
  return {
    snapshot: async () => ({
      cursor: 1,
      connected: true,
      hello: {server_id: 'stub', conversations: [{conversation_id: 'a', title: 'A'}], default_conversation_id: 'a'},
      commands: [],
    }) as TextSnapshot,
    history: async () => ({entries: [entry], next_before_seq: null}) as TextHistoryPage,
    get: async () => entry,
    submit: async () => ({local_id: 'stub'}),
    cancel: async () => ({}),
    retry: async () => ({}),
    discard: async () => ({}),
    subscribe: () => Promise.resolve(() => {}),
  };
}

const drafts: AssistantDrafts = {read: async () => null, save: async () => undefined};

test('не скрывает требование явного восстановления и не читает legacy aliases', async () => {
  const fixture = scenario([]);
  const reads: unknown[] = []; const writes: unknown[] = [];
  const page = await mountPanel(fixture.client, {drafts: {
    read: async key => {reads.push(key); throw new UiSdkError('draft_recovery_required', 'private diagnostic');},
    save: async key => {writes.push(key);},
  }});
  await expect.element(page.getByText('Сохранённый текст требует явного выбора. Закройте приложение и выполните восстановление черновиков.', {exact:true})).toBeVisible();
  await expect.element(page.getByTestId('assistant-input')).toBeDisabled();
  expect(reads).toHaveLength(1);
  expect((reads[0] as Record<string, unknown>)['scope_key']).toBe('assistant:a');
  expect(writes).toEqual([]);
  expect(fixture.calls.submit).toEqual([]);
});

test('после неизвестного исхода сохранения оставляет текст для копирования и просит перезапуск', async () => {
  const fixture = scenario([]);
  const writes: unknown[] = [];
  const page = await mountPanel(fixture.client, {drafts: {
    read: async () => ({text:'before'}),
    save: async (key,value) => {writes.push({key,value}); throw new UiSdkError('draft_publication_unknown','private hashes');},
  }});
  const input=page.getByTestId('assistant-input');
  await expect.element(input).toHaveValue('before');
  let inputEvents=0;
  const changed=() => {inputEvents++;};
  input.element().addEventListener('input',changed);
  await input.fill('after\nkeep for recovery');
  await expect.element(page.getByText('Сохранение не подтверждено. Скопируйте набранный текст перед перезапуском приложения.', {exact:true})).toBeVisible();
  await expect.element(input).toHaveValue('after\nkeep for recovery');
  expect(inputEvents).toBeGreaterThan(0);
  expect(writes).toHaveLength(inputEvents);
  fixture.notify();
  await new Promise<void>(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done())));
  expect(writes).toHaveLength(inputEvents);
  input.element().removeEventListener('input',changed);
  expect(fixture.calls.submit).toEqual([]);
});

declare module 'vitest/browser' {
  interface BrowserCommands {
    assistantExternalRequests(operation: 'start' | 'finish'): Promise<string[]>;
  }
}

function scenario(entries: TextEntry[] = [wireEntry]) {
  const state = {entries, commands: [] as TextOutboxCommand[], connected: true, cursor: 1};
  const calls = {
    submit: [] as Array<Parameters<AssistantTextClient['submit']>>,
    cancel: [] as Array<[string, string]>,
    retry: [] as string[],
    discard: [] as string[],
  };
  let listener: ((event: TextEvent) => void) | null = null;
  const client: AssistantTextClient = {
    snapshot: async () => {
      const directory = {server_id: 'fixture', conversations: [{conversation_id: 'a', title: 'Первый'}, {conversation_id: 'b', title: 'Второй'}], default_conversation_id: 'a'};
      return {cursor: state.cursor, connected: state.connected, hello: state.connected ? directory : null, remembered_directory: directory, commands: state.commands};
    },
    history: async (id, before) => {
      const matching = state.entries.filter(entry => entry.conversation_id === id && (before === null || entry.accepted_seq < before));
      const entries = matching.slice(-10);
      return {entries, next_before_seq: matching.length > entries.length ? entries[0]!.accepted_seq : null};
    },
    get: async (id, turn) => state.entries.find(entry => entry.conversation_id === id && entry.turn_id === turn)!,
    submit: async (...args) => {calls.submit.push(args); return {local_id: 'local-1'};},
    cancel: async (...args) => {calls.cancel.push(args);},
    retry: async id => {calls.retry.push(id);},
    discard: async id => {calls.discard.push(id);},
    subscribe: async handler => {listener = handler; return () => {listener = null;};},
  };
  return {state, calls, client, notify: () => listener?.({seq: ++state.cursor, kind: 'changed'})};
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => {resolve = done; reject = fail;});
  return {promise, resolve, reject};
}

function keepSubmittedCommands(fixture: ReturnType<typeof scenario>): void {
  fixture.client.submit = async (...args) => {
    fixture.calls.submit.push(args);
    const local = fixture.calls.submit.length;
    const localId = `local-${local}`;
    fixture.state.commands.push({local_id: localId, local_seq: local, server_id: 'fixture', mutation: {op: 'submit', conversation_id: args[0], input_id: `pending-input-${local}`, text: args[1], mode: args[2], target_turn_id: args[3]}, state: 'pending', receipt: null, error: null});
    return {local_id: localId};
  };
}

test('ответ по результату работы остаётся отдельным ходом ассистента', async () => {
  const event: TextEntry = {
    ...wireEntry,
    turn_id: 'reaction-1',
    trigger: {kind: 'programmatic', event_kind: 'work_result', payload: {}, event_id: 'work:work_1:result_1', source_ref: '{"result_id":"result_1","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","work_ref":{"provider_instance_id":"work","work_id":"work_1"}}'},
    reply: {reply_id: 'reply-reaction', text: 'Проверка закончена', handoff: 'accepted'},
  };
  const page = await mountPanel(stubClient(event));
  const row = page.getByTestId('assistant-message');
  await expect.element(row).toHaveAttribute('data-mine', 'false');
  await expect.element(page.getByTestId('assistant-reply')).toHaveTextContent('Проверка закончена');
  expect(row.element().textContent).not.toContain('Задача a1.');
  expect(page.getByTestId('assistant-stop').elements()).toHaveLength(0);
});

test('сохранённая ошибка хода видна после чтения истории', async () => {
  const page = await mountPanel(stubClient({...wireEntry, state: 'failed', reply: null, error: {code: 'failed', message: 'ход завершился с ошибкой'}}));
  await expect.element(page.getByTestId('assistant-row-error')).toHaveTextContent('ход завершился с ошибкой');
});

const viewport = {width: window.innerWidth, height: window.innerHeight};
const mounted: Array<{unmount(): void}> = [];
afterEach(async () => {
  for (const page of mounted.splice(0)) page.unmount();
  document.documentElement.removeAttribute('data-theme');
  await browserPage.viewport(viewport.width, viewport.height);
});

async function mountPanel(client: AssistantTextClient, options: {width?: number; height?: number; drafts?: AssistantDrafts} = {}) {
  const page = await render(defineComponent({
    setup() {
      const context = createUiPluginContext({
        bridge: {} as never,
        mount: MOUNT,
        scope: createMountScope(),
        design: productDesign(),
        state: null,
        catalogToken: 'panel-browser',
        hostEpoch: 'epoch-panel',
        catalogRevision: 'rev-panel',
        navigation: {openSurface: () => Promise.resolve()},
      });
      provide(UI_CONTEXT_KEY, context);
      return () => h('div', {style: {width: `${options.width ?? 420}px`, height: `${options.height ?? 640}px`}}, [h(AssistantPanel, {client, drafts: options.drafts ?? drafts})]);
    },
  }));
  mounted.push(page);
  return page;
}

test('ответ виден в своём отвеченном ходе на фактическом wire DTO', async () => {
  const page = await mountPanel(stubClient(wireEntry));
  await expect.element(page.getByTestId('assistant-message')).toBeInTheDocument();
  const rows = page.getByTestId('assistant-message').elements();
  expect(rows).toHaveLength(1);
  const row = rows[0] as HTMLElement;
  expect(row.getAttribute('data-mine')).toBe('true');
  expect(row.textContent).toContain('Задача a1.');
  const reply = page.getByTestId('assistant-reply');
  await expect.element(reply).toBeInTheDocument();
  expect(reply.element()?.textContent?.trim()).toBe('Ответ на a1.');
});

test('Markdown ответа создаёт абзацы, выделения, списки, код и таблицу', async () => {
  const text = 'Первый абзац с **выделением**.\n\nВторой абзац.\n\n- Один\n- Два\n\n```js\nconst x = "<tag>";\n```\n\n| Имя | Число |\n| --- | --- |\n| Тест | 2 |';
  const page = await mountPanel(stubClient({...wireEntry, reply: {...wireEntry.reply!, text}}));
  const reply = page.getByTestId('assistant-reply');
  await expect.element(reply).toBeInTheDocument();
  expect(reply.element().querySelectorAll('p')).toHaveLength(2);
  expect(reply.element().querySelector('strong')?.textContent).toBe('выделением');
  expect(reply.element().querySelectorAll('li')).toHaveLength(2);
  expect(reply.element().querySelector('pre code')?.textContent).toContain('const x = "<tag>";');
  expect(reply.element().querySelector('table tbody td')?.textContent).toBe('Тест');
});

test('ввод и ответ разделены, служебное answered не видно', async () => {
  const page = await mountPanel(stubClient(wireEntry));
  await expect.element(page.getByTestId('assistant-reply')).toBeInTheDocument();
  expect(page.getByTestId('assistant-own').elements()).toHaveLength(1);
  expect(page.getByTestId('assistant-message').element().textContent).not.toContain('answered');
});

test('не выполняет HTML и не загружает внешние ресурсы из Markdown', async () => {
  await commands.assistantExternalRequests('start');
  try {
    const text = [
      '<script>globalThis.__replyExecuted = true</script>',
      '<img src="https://outside.invalid/raw.png" onerror="globalThis.__replyExecuted = true">',
      '<iframe src="https://outside.invalid/frame"></iframe>',
      '<svg><foreignObject><iframe src="https://outside.invalid/nested"></iframe></foreignObject></svg>',
      '<style>body{background:url(https://outside.invalid/style)}</style>',
      '![Картинка](https://outside.invalid/image.png)',
      '[Опасно](javascript:alert(1)) [Данные](data:text/html,evil) [Относительно](//outside.invalid/next)',
      '[С пробелами](java&#x09;script:alert(1)) [Файл](file:///tmp/a) [С ключом](https://name:secret@outside.invalid/)',
      '[Можно](https://example.org/page) **Текст**',
      '[**С кавычками**](https://example.org/?q=%22%3E%3Cimg%20src=x%3E&x=%26quot%3B)',
      '```html\n<img src="https://outside.invalid/code.png">\n```',
    ].join('\n\n');
    const own = '**<img src="https://outside.invalid/owner.png">**';
    const page = await mountPanel(stubClient({...wireEntry, trigger: {kind: 'user_input', input_id: 'in-1', text: own}, reply: {...wireEntry.reply!, text}}));
    const reply = page.getByTestId('assistant-reply');
    await expect.element(reply).toBeInTheDocument();
    expect(reply.element().querySelectorAll('script,img,iframe,svg,math,style,video,audio,object,embed')).toHaveLength(0);
    expect(reply.element().querySelectorAll('a,[role=link]')).toHaveLength(0);
    expect(reply.element().textContent).toContain('Можно (https://example.org/page)');
    expect(reply.element().textContent).toContain('С кавычками (https://example.org/?q=%22%3E%3Cimg%20src=x%3E&x=%26quot%3B)');
    expect(page.getByTestId('assistant-own').element().textContent).toBe(own);
    expect(page.getByTestId('assistant-own').element().querySelectorAll('img,strong')).toHaveLength(0);
    expect(reply.element().querySelector('strong')?.textContent).toBe('Текст');
    expect(reply.element().querySelector('code')?.textContent).toContain('<img src=');
    expect((globalThis as {__replyExecuted?: boolean}).__replyExecuted).toBeUndefined();
  } finally {
    expect(await commands.assistantExternalRequests('finish')).toEqual([]);
  }
});

test.each([[420, 640], [320, 400]])('светлая и тёмная панель %sx%s читаются без выхода за край', async (width, height) => {
  await browserPage.viewport(width, height);
  const text = `Обычный абзац.\n\n**Выделение** и ${'длиннаяссылка'.repeat(20)}\n\n\`\`\`text\n${'длинная строка кода '.repeat(40)}\n\`\`\``;
  const page = await mountPanel(stubClient({...wireEntry, trigger: {kind: 'user_input', input_id: 'in-1', text: 'Мой вопрос'}, reply: {...wireEntry.reply!, text}}), {width, height});
  await expect.element(page.getByTestId('assistant-reply')).toBeInTheDocument();
  await document.fonts.load('400 14px Commissioner', 'Жж Aa');
  await document.fonts.load('600 14px Commissioner', 'Жж Aa');
  await document.fonts.ready;
  expect([...document.fonts].filter(font => font.family.includes('Commissioner') && font.status === 'loaded').length).toBeGreaterThan(0);
  for (const theme of ['light', 'dark']) {
    document.documentElement.setAttribute('data-theme', theme);
    const panel = page.getByTestId('assistant-panel').element() as HTMLElement;
    const feed = page.getByTestId('assistant-feed').element() as HTMLElement;
    const composer = page.getByTestId('assistant-composer').element() as HTMLElement;
    const own = page.getByTestId('assistant-own').element() as HTMLElement;
    const reply = page.getByTestId('assistant-reply').element() as HTMLElement;
    const button = page.getByTestId('assistant-send').element() as HTMLElement;
    const textarea = page.getByTestId('assistant-input').element() as HTMLElement;
    const pre = reply.querySelector('pre')!;
    expect(getComputedStyle(panel).fontFamily).toContain('Commissioner');
    expect(getComputedStyle(button).fontFamily).toContain('Commissioner');
    expect(getComputedStyle(textarea).fontFamily).toContain('Commissioner');
    expect(getComputedStyle(reply).fontSize).toBe('14px');
    expect(parseFloat(getComputedStyle(reply).lineHeight)).toBeGreaterThanOrEqual(20);
    expect(getComputedStyle(own).backgroundColor).not.toBe('rgba(0, 0, 0, 0)');
    expect(getComputedStyle(reply).backgroundColor).toBe('rgba(0, 0, 0, 0)');
    expect(own.getBoundingClientRect().left).toBeGreaterThan(reply.getBoundingClientRect().left);
    expect(own.getBoundingClientRect().bottom).toBeLessThanOrEqual(reply.getBoundingClientRect().top);
    expect(feed.getBoundingClientRect().bottom).toBeLessThanOrEqual(composer.getBoundingClientRect().top + 1);
    expect(composer.getBoundingClientRect().bottom).toBeLessThanOrEqual(panel.getBoundingClientRect().bottom + 1);
    expect(button.getBoundingClientRect().right).toBeLessThanOrEqual(panel.getBoundingClientRect().right);
    expect(button.getBoundingClientRect().bottom).toBeLessThanOrEqual(panel.getBoundingClientRect().bottom);
    expect(panel.scrollWidth).toBeLessThanOrEqual(panel.clientWidth);
    expect(pre.scrollWidth).toBeGreaterThan(pre.clientWidth);
    expect(getComputedStyle(pre).overflowX).toBe('auto');
    expect(textarea.getBoundingClientRect().height).toBeGreaterThanOrEqual(56);
    expect(getComputedStyle(textarea).maxHeight).toBe(height <= 480 ? '88px' : '144px');
  }
});

test('остановка отменяет точный running turn один раз и не повторяет поручение', async () => {
  const fixture = scenario([{...wireEntry, state: 'running', reply: null}]);
  const held = deferred<unknown>();
  fixture.client.cancel = async (...args) => {fixture.calls.cancel.push(args); return held.promise;};
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-stop')).toBeInTheDocument();
  const stop = page.getByTestId('assistant-stop').element() as HTMLButtonElement;
  stop.click();
  stop.click();
  await expect.poll(() => fixture.calls.cancel).toEqual([['a', 'a1']]);
  expect(fixture.calls.submit).toEqual([]);
  await expect.element(page.getByTestId('assistant-state')).toMatchTextContent('Готовлю ответ');
  fixture.state.entries = [{...wireEntry, state: 'running', cancel_requested: true, reply: null}];
  held.resolve(null);
  await expect.element(page.getByTestId('assistant-state')).toHaveTextContent('Отмена запрошена');
  expect(page.getByTestId('assistant-stop').elements()).toHaveLength(0);
  fixture.state.entries = [{...wireEntry, state: 'cancelled', cancel_requested: true, reply: null}];
  fixture.notify();
  await expect.element(page.getByTestId('assistant-state')).toHaveTextContent('Отменено');
  expect(page.getByTestId('assistant-reply').elements()).toHaveLength(0);
});

test('очередь отменяется отдельно, composer interrupt отправляет новый текст в точный active turn', async () => {
  const fixture = scenario([{...wireEntry, state: 'running', reply: null}, {...wireEntry, turn_id: 'a2', accepted_seq: 2, state: 'queued', reply: null}]);
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-cancel')).toBeInTheDocument();
  await page.getByTestId('assistant-cancel').click();
  await expect.poll(() => fixture.calls.cancel).toEqual([['a', 'a2']]);
  await page.getByTestId('assistant-mode-interrupt').click();
  await page.getByTestId('assistant-input').fill('Новый вопрос');
  await page.getByTestId('assistant-send').click();
  await expect.poll(() => fixture.calls.submit).toEqual([['a', 'Новый вопрос', 'interrupt', 'a1']]);
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('');
});

test('pending и blocked outbox показываются честно, повтор и удаление адресуют только blocked ввод', async () => {
  const fixture = scenario([]);
  fixture.state.connected = false;
  fixture.state.commands = ['pending', 'blocked'].map((state, index) => ({local_id: `l${index}`, local_seq: index + 1, server_id: 'fixture', mutation: {op: 'submit', conversation_id: 'a', input_id: `in-${index}`, text: `Сообщение ${index}`, mode: 'queued'}, state: state as TextOutboxCommand['state'], receipt: null, error: state === 'blocked' ? 'Нет связи с сервером' : null}));
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-retry')).toBeInTheDocument();
  expect(page.getByTestId('assistant-retry').elements()).toHaveLength(1);
  expect(page.getByTestId('assistant-state').elements().map(element => element.textContent)).toEqual(['Отправлю после подключения', 'Сообщение не отправлено']);
  await page.getByTestId('assistant-retry').click();
  await expect.poll(() => fixture.calls.retry).toEqual(['l1']);
  await page.getByTestId('assistant-discard').click();
  await expect.poll(() => fixture.calls.discard).toEqual(['l1']);
  expect(fixture.calls.submit).toEqual([]);
});

test('после запуска без hello сохранённая очередь видна и восстанавливается без повторной отправки', async () => {
  const fixture = scenario([]);
  const snapshot = fixture.client.snapshot;
  let offline = true;
  fixture.client.snapshot = async () => ({...await snapshot(), connected: !offline, hello: offline ? null : (await snapshot()).hello, remembered_directory: null});
  fixture.state.commands = [{local_id: 'saved', local_seq: 1, server_id: 'fixture', mutation: {op: 'submit', conversation_id: 'a', input_id: 'in-1', text: 'Сохранённое сообщение', mode: 'queued'}, state: 'pending', receipt: null, error: null}];
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-offline-queue')).toHaveTextContent('Сохранено сообщений: 1. Они отправятся после подключения.');
  await expect.element(page.getByTestId('assistant-connection')).toHaveTextContent('Нет связи');
  await expect.element(page.getByTestId('assistant-input')).toBeDisabled();
  expect(page.getByTestId('assistant-message').elements()).toHaveLength(0);
  offline = false;
  fixture.notify();
  await expect.element(page.getByTestId('assistant-own')).toHaveTextContent('Сохранённое сообщение');
  expect(page.getByTestId('assistant-offline-queue').elements()).toHaveLength(0);
  fixture.state.entries = [wireEntry];
  fixture.state.commands = [{...fixture.state.commands[0]!, state: 'confirmed', receipt: {turn_id: 'a1'}}];
  fixture.notify();
  await expect.element(page.getByTestId('assistant-reply')).toHaveTextContent('Ответ на a1.');
  expect(page.getByTestId('assistant-message').elements()).toHaveLength(1);
  expect(fixture.calls.submit).toEqual([]);
});

test('после холодного запуска без очереди восстанавливает черновик из сохранённого списка разговоров', async () => {
  const fixture = scenario([]);
  const snapshot = fixture.client.snapshot;
  const directory = (await snapshot()).hello!;
  fixture.state.connected = false;
  fixture.client.snapshot = async () => ({...await snapshot(), hello: null, remembered_directory: directory});
  const reads: string[] = [];
  fixture.client.history = async id => {reads.push(id); throw new Error('offline history');};
  fixture.client.get = async () => {reads.push('get'); throw new Error('offline get');};
  const store = new Map<string, unknown>([['assistant:a', {text: 'Сохранённый черновик\nВторая строка'}]]);
  const drafts: AssistantDrafts = {
    read: async key => store.get(String(key['scope_key'])) ?? null,
    save: async (key, value) => {store.set(String(key['scope_key']), value);},
  };
  const page = await mountPanel(fixture.client, {drafts});
  const input = page.getByTestId('assistant-input');
  await expect.element(input).toHaveValue('Сохранённый черновик\nВторая строка');
  await expect.element(input).toBeEnabled();
  await expect.element(page.getByTestId('assistant-connection')).toHaveTextContent('Нет связи');
  await expect.element(page.getByText('История появится после подключения.')).toBeInTheDocument();
  expect(fixture.state.commands).toEqual([]);
  expect(reads).toEqual([]);
  await input.fill('Новый текст после восстановления');
  fixture.notify();
  await expect.poll(() => store.get('assistant:a')).toEqual({text: 'Новый текст после восстановления'});
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
  await expect.element(input).toHaveValue('Новый текст после восстановления');
  expect(reads).toEqual([]);
  page.unmount();
  const reopened = await mountPanel(fixture.client, {drafts});
  await expect.element(reopened.getByTestId('assistant-input')).toHaveValue('Новый текст после восстановления');
  await expect.element(reopened.getByTestId('assistant-input')).toBeEnabled();
});

test('отключённый live hello без сохранённого списка не выбирает разговор', async () => {
  const fixture = scenario([]);
  const snapshot = fixture.client.snapshot;
  fixture.client.snapshot = async () => ({...await snapshot(), connected: false, remembered_directory: null});
  const reads: string[] = [];
  const page = await mountPanel(fixture.client, {drafts: {
    read: async key => {reads.push(String(key['scope_key'])); return {text: 'Нельзя выбирать из старого live hello'};},
    save: async () => undefined,
  }});
  await expect.element(page.getByTestId('assistant-connection')).toHaveTextContent('Нет связи');
  await expect.element(page.getByTestId('assistant-input')).toBeDisabled();
  expect(reads).toEqual([]);
});

test('свежий список без текущего разговора сохраняет текст и предлагает единственный другой без переноса', async () => {
  const fixture = scenario();
  const snapshot = fixture.client.snapshot;
  let directory = (await snapshot()).hello!;
  fixture.client.snapshot = async () => ({...await snapshot(), hello: directory});
  const reads: string[] = [];
  const history = fixture.client.history;
  fixture.client.history = async (...args) => {reads.push(args[0]); return history(...args);};
  const store = new Map<string, unknown>([['assistant:b', {text: 'Свой черновик второго'}]]);
  fixture.state.commands = [{local_id: 'unknown', local_seq: 1, server_id: 'fixture', mutation: {op: 'submit', conversation_id: 'unknown', input_id: 'unknown-input', text: 'Текст другого неизвестного разговора', mode: 'queued'}, state: 'pending', receipt: null, error: null}];
  const commands = JSON.stringify(fixture.state.commands);
  const drafts: AssistantDrafts = {
    read: async key => store.get(String(key['scope_key'])) ?? null,
    save: async (key, value) => {store.set(String(key['scope_key']), value);},
  };
  const page = await mountPanel(fixture.client, {drafts});
  const input = page.getByTestId('assistant-input');
  await expect.element(page.getByTestId('assistant-reply')).toHaveTextContent('Ответ на a1.');
  await input.fill('Текст оставшегося без доступа разговора');
  await expect.poll(() => store.get('assistant:a')).toEqual({text: 'Текст оставшегося без доступа разговора'});
  const initialReads = reads.length;
  const late = deferred<TextHistoryPage>();
  fixture.client.history = async id => {reads.push(id); return late.promise;};
  fixture.notify();
  await expect.poll(() => reads.length).toBe(initialReads + 1);
  const before = reads.length;
  directory = {...directory, conversations: [{conversation_id: 'b', title: 'Второй'}], default_conversation_id: 'b'};
  fixture.notify();
  await expect.element(page.getByTestId('assistant-conversation-unavailable')).toMatchTextContent('Этот разговор больше недоступен.');
  late.resolve({entries: [{...wireEntry, reply: {...wireEntry.reply!, text: 'Поздний ответ удалённого разговора'}}], next_before_seq: null});
  await expect.element(input).toHaveValue('Текст оставшегося без доступа разговора');
  await expect.element(page.getByTestId('assistant-send')).toBeDisabled();
  await expect.element(page.getByTestId('assistant-reply')).toHaveTextContent('Ответ на a1.');
  input.element().dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  fixture.notify();
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
  expect(reads.length).toBe(before);
  expect(fixture.calls.submit).toEqual([]);
  fixture.client.history = history;
  await page.getByRole('button', {name: 'Второй'}).click();
  await expect.element(input).toHaveValue('Свой черновик второго');
  await expect.element(page.getByTestId('assistant-send')).toBeEnabled();
  expect(page.getByTestId('assistant-conversation-unavailable').elements()).toHaveLength(0);
  expect(store.get('assistant:a')).toEqual({text: 'Текст оставшегося без доступа разговора'});
  expect(store.get('assistant:b')).toEqual({text: 'Свой черновик второго'});
  expect(JSON.stringify(fixture.state.commands)).toBe(commands);
  expect(page.getByTestId('assistant-own').elements()).toHaveLength(0);
  expect(fixture.calls.submit).toEqual([]);
});

test('после потери связи показывает сохранённое сообщение без offline чтения истории и не дублирует при восстановлении', async () => {
  const fixture = scenario();
  keepSubmittedCommands(fixture);
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-reply')).toBeInTheDocument();
  const history = fixture.client.history;
  let offlineReads = 0;
  fixture.client.history = async () => {offlineReads += 1; throw new Error('offline history');};
  fixture.state.connected = false;
  fixture.notify();
  await expect.element(page.getByTestId('assistant-connection')).toHaveTextContent('Нет связи');
  await page.getByTestId('assistant-input').fill('Сообщение без связи');
  await page.getByTestId('assistant-send').click();
  await expect.poll(() => fixture.calls.submit.length).toBe(1);
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
  expect(page.getByTestId('assistant-own').elements().map(element => element.textContent)).toContain('Сообщение без связи');
  await expect.element(page.getByTestId('assistant-state')).toHaveTextContent('Отправлю после подключения');
  expect(offlineReads).toBe(0);
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('');
  await expect.element(page.getByTestId('assistant-reply')).toHaveTextContent('Ответ на a1.');
  fixture.client.history = history;
  fixture.state.connected = true;
  fixture.state.entries.push({...wireEntry, turn_id: 'a2', accepted_seq: 2, trigger: {kind: 'user_input', input_id: 'pending-input-1', text: 'Сообщение без связи'}, reply: {...wireEntry.reply!, text: 'Ответ после подключения'}});
  fixture.state.commands = [{...fixture.state.commands[0]!, state: 'confirmed', receipt: {turn_id: 'a2'}}];
  fixture.notify();
  await expect.element(page.getByText('Ответ после подключения', {exact: true})).toBeInTheDocument();
  expect(page.getByTestId('assistant-message').elements()).toHaveLength(2);
  expect(page.getByTestId('assistant-own').elements().filter(element => element.textContent === 'Сообщение без связи')).toHaveLength(1);
  expect(fixture.calls.submit).toEqual([['a', 'Сообщение без связи', 'queued', null]]);
});

test.each(['ответ', 'ошибка'])('локальная очередь обновляется при уже ожидающей истории: %s', async result => {
  const fixture = scenario();
  keepSubmittedCommands(fixture);
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-reply')).toBeInTheDocument();
  const held = deferred<TextHistoryPage>();
  let reads = 0;
  fixture.client.history = async () => {reads += 1; return held.promise;};
  fixture.notify();
  await expect.poll(() => reads).toBe(1);
  try {
    fixture.state.connected = false;
    fixture.notify();
    await page.getByTestId('assistant-input').fill('Во время ожидания истории');
    await page.getByTestId('assistant-send').click();
    await expect.poll(() => fixture.calls.submit.length).toBe(1);
    await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
    expect(page.getByTestId('assistant-own').elements().map(element => element.textContent)).toContain('Во время ожидания истории');
    await expect.element(page.getByTestId('assistant-connection')).toHaveTextContent('Нет связи');
    await expect.element(page.getByTestId('assistant-state')).toHaveTextContent('Отправлю после подключения');
    expect(reads).toBe(1);
  } finally {
    if (result === 'ошибка') held.reject(new Error('connection lost during history'));
    else held.resolve({entries: [wireEntry], next_before_seq: null});
  }
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
  await expect.element(page.getByTestId('assistant-state')).toHaveTextContent('Отправлю после подключения');
  expect(page.getByTestId('assistant-message').elements()).toHaveLength(2);
  expect(reads).toBe(1);
  expect(fixture.calls.submit).toHaveLength(1);
});

test('IME и Shift+Enter не отправляют, черновики сохраняются при вводе и отдельно для разговоров', async () => {
  const fixture = scenario([]);
  const store = new Map<string, unknown>();
  const drafts: AssistantDrafts = {read: async key => store.get(String(key['scope_key'])) ?? null, save: async (key, value) => {store.set(String(key['scope_key']), value);}};
  const page = await mountPanel(fixture.client, {drafts});
  const input = page.getByTestId('assistant-input');
  await expect.element(input).toBeEnabled();
  await input.fill('Черновик А');
  const element = input.element();
  element.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
  element.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  element.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true}));
  element.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', shiftKey: true, bubbles: true, cancelable: true}));
  element.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', isComposing: true, bubbles: true, cancelable: true}));
  expect(fixture.calls.submit).toEqual([]);
  await expect.poll(() => store.get('assistant:a')).toEqual({text: 'Черновик А'});
  await page.getByRole('button', {name: 'Второй'}).click();
  await expect.element(input).toHaveValue('');
  await expect.element(input).toBeEnabled();
  await input.fill('Черновик Б');
  await page.getByRole('button', {name: 'Первый'}).click();
  await expect.element(input).toHaveValue('Черновик А');
  await expect.element(input).toBeEnabled();
  await page.getByTestId('assistant-mode-interrupt').click();
  await page.getByTestId('assistant-send').click();
  await expect.element(page.getByTestId('assistant-bad')).toMatchTextContent('Сейчас нет ответа, который можно прервать.');
  await expect.element(input).toHaveValue('Черновик А');
  expect(fixture.calls.submit).toEqual([]);
  await page.getByTestId('assistant-mode-queued').click();
  input.element().dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await expect.poll(() => fixture.calls.submit).toEqual([['a', 'Черновик А', 'queued', null]]);
  await expect.poll(() => store.get('assistant:a')).toEqual({text: ''});
  expect(store.get('assistant:b')).toEqual({text: 'Черновик Б'});
});

test('не стирает новый текст, набранный до подтверждения предыдущей отправки', async () => {
  const fixture = scenario([]);
  const held = deferred<{local_id: string}>();
  fixture.client.submit = async (...args) => {fixture.calls.submit.push(args); return held.promise;};
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-input')).toBeEnabled();
  await page.getByTestId('assistant-input').fill('Первое');
  await page.getByTestId('assistant-send').click();
  await expect.element(page.getByTestId('assistant-send')).toBeDisabled();
  await page.getByTestId('assistant-input').fill('Следующее');
  held.resolve({local_id: 'l1'});
  await expect.element(page.getByTestId('assistant-send')).toBeEnabled();
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('Следующее');
  expect(fixture.calls.submit).toEqual([['a', 'Первое', 'queued', null]]);
});

test('переключение во время загрузки черновика не затирает ещё не прочитанный текст', async () => {
  const fixture = scenario([]);
  const snapshot = fixture.client.snapshot;
  fixture.client.snapshot = async () => ({...await snapshot(), hello: {server_id: 'fixture', conversations: [{conversation_id: 'main', title: 'Главный'}, {conversation_id: 'a', title: 'Первый'}, {conversation_id: 'b', title: 'Второй'}], default_conversation_id: 'main'}});
  const held = deferred<unknown>();
  const store = new Map<string, unknown>([['assistant:a', {text: 'Важный черновик'}]]);
  const writes: Array<{key: string; value: unknown}> = [];
  let reading = false;
  let released = false;
  const drafts: AssistantDrafts = {
    read: async key => {
      if (key['scope_key'] === 'assistant:a' && !released) {
        reading = true;
        return held.promise;
      }
      return store.get(String(key['scope_key'])) ?? null;
    },
    save: async (key, value) => {
      writes.push({key: String(key['scope_key']), value});
      store.set(String(key['scope_key']), value);
    },
  };
  const page = await mountPanel(fixture.client, {drafts});
  await expect.element(page.getByTestId('assistant-input')).toBeEnabled();
  await page.getByRole('button', {name: 'Первый'}).click();
  await expect.poll(() => reading).toBe(true);
  try {
    (page.getByRole('button', {name: 'Второй'}).element() as HTMLButtonElement).click();
    await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
    expect(writes.filter(write => write.key === 'assistant:a')).toEqual([]);
    expect(store.get('assistant:a')).toEqual({text: 'Важный черновик'});
    await expect.element(page.getByRole('button', {name: 'Второй'})).toBeDisabled();
  } finally {
    released = true;
    held.resolve({text: 'Важный черновик'});
  }
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('Важный черновик');
  await expect.element(page.getByRole('button', {name: 'Второй'})).toBeEnabled();
  await page.getByRole('button', {name: 'Второй'}).click();
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('');
  await expect.element(page.getByTestId('assistant-input')).toBeEnabled();
  expect(store.get('assistant:a')).toEqual({text: 'Важный черновик'});
});

test('при отказе сохранения остаётся в разговоре с новым текстом, повтор сохраняет его до перехода', async () => {
  const fixture = scenario([]);
  const store = new Map<string, unknown>([['assistant:a', {text: 'Сохранено раньше'}]]);
  let failed = true;
  const drafts: AssistantDrafts = {
    read: async key => store.get(String(key['scope_key'])) ?? null,
    save: async (key, value) => {
      if (failed) throw new Error('fixture save failure');
      store.set(String(key['scope_key']), value);
    },
  };
  const page = await mountPanel(fixture.client, {drafts});
  const input = page.getByTestId('assistant-input');
  await expect.element(input).toHaveValue('Сохранено раньше');
  await input.fill('Новый несохранённый текст');
  await expect.element(page.getByTestId('assistant-bad')).toMatchTextContent('Не удалось сохранить');
  await page.getByRole('button', {name: 'Второй'}).click();
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
  expect((input.element() as HTMLTextAreaElement).value).toBe('Новый несохранённый текст');
  await expect.element(page.getByRole('button', {name: 'Первый'})).toHaveAttribute('aria-current', 'page');
  await expect.element(page.getByTestId('assistant-bad')).toMatchTextContent('Не удалось сохранить');
  expect(store.get('assistant:a')).toEqual({text: 'Сохранено раньше'});
  failed = false;
  await page.getByTestId('assistant-refresh').click();
  await expect.poll(() => store.get('assistant:a')).toEqual({text: 'Новый несохранённый текст'});
  await expect.element(input).toHaveValue('Новый несохранённый текст');
  expect(page.getByTestId('assistant-bad').elements()).toHaveLength(0);
  await page.getByRole('button', {name: 'Второй'}).click();
  await expect.element(input).toHaveValue('');
  await expect.element(input).toBeEnabled();
  await page.getByRole('button', {name: 'Первый'}).click();
  await expect.element(input).toHaveValue('Новый несохранённый текст');
});

test('при отказе чтения не разрешает писать поверх черновика и повторяет именно чтение', async () => {
  const fixture = scenario([]);
  const store = new Map<string, unknown>([['assistant:b', {text: 'Важный черновик Б'}]]);
  const writes: string[] = [];
  let failed = true;
  let reads = 0;
  const drafts: AssistantDrafts = {
    read: async key => {
      if (key['scope_key'] === 'assistant:b') {
        reads += 1;
        if (failed) throw new Error('fixture read failure');
      }
      return store.get(String(key['scope_key'])) ?? null;
    },
    save: async (key, value) => {
      writes.push(String(key['scope_key']));
      store.set(String(key['scope_key']), value);
    },
  };
  const page = await mountPanel(fixture.client, {drafts});
  const input = page.getByTestId('assistant-input');
  await expect.element(input).toBeEnabled();
  await page.getByRole('button', {name: 'Второй'}).click();
  await expect.element(page.getByTestId('assistant-bad')).toMatchTextContent('Не удалось загрузить набранный текст');
  expect((input.element() as HTMLTextAreaElement).disabled).toBe(true);
  await expect.element(page.getByTestId('assistant-send')).toBeDisabled();
  fixture.notify();
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
  await expect.element(page.getByTestId('assistant-bad')).toMatchTextContent('Не удалось загрузить набранный текст');
  await page.getByTestId('assistant-refresh').click();
  await expect.poll(() => reads).toBe(2);
  await expect.element(input).toBeDisabled();
  await expect.element(page.getByTestId('assistant-bad')).toMatchTextContent('Не удалось загрузить набранный текст');
  expect(writes).not.toContain('assistant:b');
  failed = false;
  await page.getByTestId('assistant-refresh').click();
  await expect.element(input).toHaveValue('Важный черновик Б');
  await expect.element(input).toBeEnabled();
  expect(reads).toBe(3);
  expect(writes).not.toContain('assistant:b');
  expect(store.get('assistant:b')).toEqual({text: 'Важный черновик Б'});
  expect(page.getByTestId('assistant-bad').elements()).toHaveLength(0);
});

test('история и события не сбрасывают загруженные строки и позицию читающего', async () => {
  const fixture = scenario(Array.from({length: 20}, (_, index) => ({...wireEntry, turn_id: `a${index + 1}`, accepted_seq: index + 1, reply: {...wireEntry.reply!, text: `Ответ ${index + 1}. ${'Много текста. '.repeat(20)}`}})));
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-older')).toBeInTheDocument();
  const feed = page.getByTestId('assistant-feed').element() as HTMLElement;
  feed.scrollTop = 0;
  feed.dispatchEvent(new Event('scroll'));
  await page.getByTestId('assistant-older').click();
  await expect.poll(() => page.getByTestId('assistant-message').elements().length).toBe(20);
  expect(page.getByTestId('assistant-older').elements()).toHaveLength(0);
  const top = feed.scrollTop;
  fixture.state.entries.push({...wireEntry, turn_id: 'a21', accepted_seq: 21});
  fixture.notify();
  await expect.poll(() => page.getByTestId('assistant-message').elements().length).toBe(21);
  expect(feed.scrollTop).toBeCloseTo(top, 0);
  feed.scrollTop = feed.scrollHeight;
  feed.dispatchEvent(new Event('scroll'));
  fixture.state.entries.push({...wireEntry, turn_id: 'a22', accepted_seq: 22});
  fixture.notify();
  await expect.poll(() => page.getByTestId('assistant-message').elements().length).toBe(22);
  await expect.poll(() => feed.scrollHeight - feed.clientHeight - feed.scrollTop).toBeLessThanOrEqual(1);
});

test('загрузка предыдущих сообщений сохраняет позицию, выбранную во время ожидания', async () => {
  const fixture = scenario(Array.from({length: 20}, (_, index) => ({...wireEntry, turn_id: `read-${index + 1}`, accepted_seq: index + 1, reply: {...wireEntry.reply!, text: `Ответ ${index + 1}. ${'Много текста. '.repeat(20)}`}})));
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-older')).toBeInTheDocument();
  const history = fixture.client.history;
  const held = deferred<TextHistoryPage>();
  let olderRequested = false;
  fixture.client.history = async (id, before, ...rest) => {
    if (before !== null) {olderRequested = true; return held.promise;}
    return history(id, before, ...rest);
  };
  const feed = page.getByTestId('assistant-feed').element() as HTMLElement;
  feed.scrollTop = 0;
  feed.dispatchEvent(new Event('scroll'));
  await page.getByTestId('assistant-older').click();
  await expect.poll(() => olderRequested).toBe(true);
  feed.scrollTop = 180;
  feed.dispatchEvent(new Event('scroll'));
  const anchor = page.getByTestId('assistant-message').elements()[0] as HTMLElement;
  const top = anchor.getBoundingClientRect().top;
  held.resolve(await history('a', 11, 10));
  await expect.poll(() => page.getByTestId('assistant-message').elements().length).toBe(20);
  await expect.poll(() => anchor.getBoundingClientRect().top).toBeCloseTo(top, 0);
  expect(fixture.calls.submit).toEqual([]);
});

test('предыдущее чтение другого разговора не блокирует и не завершает текущую подгрузку', async () => {
  const entries = ['a', 'b'].flatMap(id => Array.from({length: 20}, (_, index) => ({...wireEntry, conversation_id: id, turn_id: `${id}-${index + 1}`, accepted_seq: index + 1})));
  const fixture = scenario(entries);
  const history = fixture.client.history;
  const old = deferred<TextHistoryPage>();
  const current = deferred<TextHistoryPage>();
  const reads: string[] = [];
  fixture.client.history = async (id, before, ...rest) => {
    if (before === null) return history(id, before, ...rest);
    reads.push(id);
    return id === 'a' ? old.promise : current.promise;
  };
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-older')).toBeInTheDocument();
  await page.getByTestId('assistant-older').click();
  await expect.poll(() => reads).toEqual(['a']);
  try {
    await page.getByRole('button', {name: 'Второй'}).click();
    await expect.element(page.getByTestId('assistant-conversation').nth(1)).toHaveAttribute('aria-current', 'page');
    await expect.element(page.getByTestId('assistant-older')).toBeEnabled();
    await page.getByTestId('assistant-older').click();
    await expect.poll(() => reads).toEqual(['a', 'b']);
    old.reject(new Error('old older page failed'));
    await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
    await expect.element(page.getByTestId('assistant-older')).toBeDisabled();
    expect(page.getByTestId('assistant-bad').elements()).toHaveLength(0);
  } finally {
    old.resolve(await history('a', 11, 10));
    current.resolve(await history('b', 11, 10));
  }
  await expect.poll(() => page.getByTestId('assistant-message').elements().length).toBe(20);
  expect(page.getByTestId('assistant-older').elements()).toHaveLength(0);
  expect(page.getByTestId('assistant-bad').elements()).toHaveLength(0);
});

test('ошибка загрузки видна, обновление разговора сохраняет набранный текст', async () => {
  const fixture = scenario();
  const history = fixture.client.history;
  fixture.client.history = async () => {throw new Error('fixture read failure');};
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-bad')).toMatchTextContent('Не удалось обновить разговор');
  await page.getByTestId('assistant-input').fill('Не потерять');
  fixture.client.history = history;
  await page.getByTestId('assistant-refresh').click();
  await expect.element(page.getByTestId('assistant-reply')).toBeInTheDocument();
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('Не потерять');
  expect(page.getByTestId('assistant-bad').elements()).toHaveLength(0);
});

test('новый программный ответ появляется без события и сохраняет набранный текст', async () => {
  const fixture = scenario();
  let reads = 0;
  const history = fixture.client.history;
  fixture.client.history = async (...args) => {reads++; return history(...args);};
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-reply')).toHaveTextContent('Ответ на a1.');
  await page.getByTestId('assistant-input').fill('Новый текст не терять');
  fixture.state.entries.push({...wireEntry, turn_id: 'failure-1', accepted_seq: 2, execution_seq: 2, trigger: {kind: 'programmatic', event_id: 'work-failure:work:w1:failure1', source_ref: '{"failure_id":"failure1"}', event_kind: 'work_failure', payload: {goal: 'Проверить проект'}}, reply: {reply_id: 'reply-failure-1', text: 'Не удалось завершить фоновую работу. Готового результата нет.', handoff: 'unknown'}});
  await expect.poll(() => page.getByTestId('assistant-message').elements().length, {timeout: 4000}).toBe(2);
  const row = page.getByTestId('assistant-message').elements()[1] as HTMLElement;
  expect(row.getAttribute('data-mine')).toBe('false');
  expect(row.textContent).toContain('Готового результата нет');
  expect(row.querySelector('[data-testid="assistant-own"]')).toBeNull();
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('Новый текст не терять');
  expect(reads).toBe(2);
  expect(fixture.calls.submit).toEqual([]);
  expect(fixture.calls.cancel).toEqual([]);
});

test('догоняющее чтение не перекрывает held history и сразу подхватывает смену разговора', async () => {
  const fixture = scenario();
  const held = deferred<TextHistoryPage>();
  const history = fixture.client.history;
  const reads: string[] = [];
  fixture.client.history = async (id, ...rest) => {
    reads.push(id);
    if (id === 'a' && reads.length === 1) return held.promise;
    return history(id, ...rest);
  };
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-input')).toBeEnabled();
  await new Promise(resolve => setTimeout(resolve, 2200));
  expect(reads).toEqual(['a']);
  fixture.state.entries.push({...wireEntry, conversation_id: 'b', turn_id: 'b1', trigger: {kind: 'programmatic', event_id: 'future:opaque', source_ref: 'opaque:not-an-url', event_kind: 'future_kind', payload: {goal: 'Событие'}}, reply: {...wireEntry.reply!, text: 'Сообщение второго разговора'}});
  await page.getByTestId('assistant-conversation').nth(1).click();
  held.resolve({entries: [wireEntry], next_before_seq: null});
  await expect.element(page.getByTestId('assistant-reply')).toHaveTextContent('Сообщение второго разговора');
  expect(reads).toEqual(['a', 'b']);
  expect(page.getByTestId('assistant-own').elements()).toHaveLength(0);
});

test('ошибка старого чтения после смены разговора не закрывает догоняющее чтение нового', async () => {
  const fixture = scenario();
  const held = deferred<TextHistoryPage>();
  const history = fixture.client.history;
  const reads: string[] = [];
  fixture.client.history = async (id, ...rest) => {
    reads.push(id);
    if (id === 'a' && reads.length === 1) return held.promise;
    return history(id, ...rest);
  };
  fixture.state.entries.push({...wireEntry, conversation_id: 'b', turn_id: 'b1', reply: {...wireEntry.reply!, text: 'Ответ второго разговора'}});
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-input')).toBeEnabled();
  await page.getByRole('button', {name: 'Второй'}).click();
  await page.getByTestId('assistant-input').fill('Черновик второго');
  held.reject(new Error('old conversation history failed'));
  await expect.poll(() => reads, {timeout: 500}).toEqual(['a', 'b']);
  await expect.element(page.getByTestId('assistant-reply')).toHaveTextContent('Ответ второго разговора');
  expect(page.getByTestId('assistant-bad').elements()).toHaveLength(0);
  await expect.element(page.getByTestId('assistant-input')).toHaveValue('Черновик второго');
  expect(fixture.calls.submit).toEqual([]);
});

test('скрытая или offline панель не опрашивает историю, focus и reconnect догоняют её', async () => {
  const fixture = scenario();
  let reads = 0;
  const history = fixture.client.history;
  fixture.client.history = async (...args) => {reads++; return history(...args);};
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-reply')).toBeInTheDocument();
  const original = Object.getOwnPropertyDescriptor(document, 'visibilityState');
  try {
    Object.defineProperty(document, 'visibilityState', {configurable: true, value: 'hidden'});
    document.dispatchEvent(new Event('visibilitychange'));
    await new Promise(resolve => setTimeout(resolve, 2200));
    expect(reads).toBe(1);
    fixture.state.connected = false;
    fixture.notify();
    await expect.element(page.getByTestId('assistant-connection')).toHaveTextContent('Нет связи');
    Object.defineProperty(document, 'visibilityState', {configurable: true, value: 'visible'});
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
    await new Promise(resolve => setTimeout(resolve, 2200));
    expect(reads).toBe(1);
    fixture.state.connected = true;
    fixture.notify();
    await expect.poll(() => reads).toBe(2);
    window.dispatchEvent(new Event('focus'));
    await expect.poll(() => reads).toBe(3);
    page.unmount();
    mounted.splice(mounted.indexOf(page), 1);
    window.dispatchEvent(new Event('focus'));
    await new Promise(resolve => setTimeout(resolve, 2200));
    expect(reads).toBe(3);
  } finally {
    if (original) Object.defineProperty(document, 'visibilityState', original);
    else Reflect.deleteProperty(document, 'visibilityState');
  }
});

test('старые показанные queued ходы обновляются точечным чтением за пределами последних десяти', async () => {
  const entries = Array.from({length: 21}, (_, index) => ({...wireEntry, turn_id: `deep-${index + 1}`, accepted_seq: index + 1, execution_seq: null, state: 'queued', reply: null}));
  const fixture = scenario(entries);
  const gets: string[] = [];
  const get = fixture.client.get;
  fixture.client.get = async (id, turn) => {gets.push(turn); return get(id, turn);};
  const page = await mountPanel(fixture.client);
  await expect.element(page.getByTestId('assistant-older')).toBeInTheDocument();
  await page.getByTestId('assistant-older').click();
  await page.getByTestId('assistant-older').click();
  await expect.poll(() => page.getByTestId('assistant-message').elements().length).toBe(21);
  fixture.state.entries[0] = {...entries[0]!, state: 'answered', execution_seq: 1, reply: {...wireEntry.reply!, text: 'Первый ход завершён'}};
  await expect.poll(() => page.getByTestId('assistant-message').elements()[0]?.textContent, {timeout: 4500}).toContain('Первый ход завершён');
  expect(gets.slice(0, 10)).toEqual(Array.from({length: 10}, (_, index) => `deep-${index + 1}`));
  expect(new Set(gets).size).toBe(gets.length);
  expect(fixture.calls.submit).toEqual([]);
});

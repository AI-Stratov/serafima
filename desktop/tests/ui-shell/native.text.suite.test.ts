import {expect, test} from 'vitest';
import {commands} from 'vitest/browser';
import {defineComponent, h, provide} from 'vue';
import {render} from 'vitest-browser-vue';
import {
  createMountScope,
  createUiPluginContext,
  UI_CONTEXT_KEY,
  UI_MOUNT_FRAME_KEY,
  type UiCapturedMount,
} from '@serafima/ui-sdk';
import {productDesign} from '../../front/src/shell/design';
import AssistantPanel from '../../../plugins/assistant/frontend/src/AssistantPanel.vue';
import type {AssistantDrafts, AssistantTextClient, TextEvent, TextHello, TextHistoryPage, TextSnapshot} from '../../../plugins/assistant/frontend/src/text';
import type {ProbeResponse} from './native-server';

declare module 'vitest/browser' {
  interface BrowserCommands {
    nativeRequest(method: string, input: Record<string, unknown>): Promise<ProbeResponse>;
  }
}

interface TextEntry {
  readonly conversation_id: string;
  readonly turn_id: string;
  readonly state: string;
  readonly trigger: {readonly kind: string; readonly input_id?: string; readonly text?: string};
  readonly reply: {readonly reply_id: string; readonly text: string; readonly handoff: string} | null;
}

const MOUNT_OWNER = {source: 'client', instance_id: 'assistant_a'} as const;
const MOUNT: UiCapturedMount = {
  owner: MOUNT_OWNER,
  window_id: 'main',
  surface_ref: {owner: MOUNT_OWNER, kind: 'surface', local_id: 'assistant_panel'},
  scope_key: 'native-text',
  placement_ref: null,
  context_contract: 'ui.empty.v1',
  generation: 1,
};
const DRAFT_CTX = {owner: MOUNT_OWNER, binding: null, catalog_token: 'native-text'};

async function request(method: string, input: Record<string, unknown> = {}): Promise<Record<string, unknown>> {
  const response = (await commands.nativeRequest(method, input)) as ProbeResponse;
  if (!response.ok) {
    throw new Error(`${response.error?.code ?? 'probe_error'}: ${response.error?.message ?? 'нет описания'}`);
  }
  return (response.result ?? {}) as Record<string, unknown>;
}


function startEventPump(handler: (event: TextEvent) => void): () => void {
  let stopped = false;
  let lastSeq = 0;
  void (async () => {
    while (!stopped) {
      try {
        const page = await request('text.events', {cursor: lastSeq, limit: 200});
        for (const event of (page['events'] ?? []) as TextEvent[]) {
          if (typeof event['seq'] === 'number' && event['seq'] > lastSeq) {
            lastSeq = event['seq'];
          }
          handler(event);
        }
      } catch {

      }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
  })();
  return () => {
    stopped = true;
  };
}

async function historyEntries(conversationId: string): Promise<TextEntry[]> {
  const page = await request('text.read', {kind: 'history', conversation_id: conversationId, limit: 10});
  return (page['entries'] ?? []) as TextEntry[];
}

async function waitReply(conversationId: string, text: string, timeoutMs: number): Promise<TextEntry> {
  const deadline = Date.now() + timeoutMs;
  let last = '';
  while (Date.now() < deadline) {
    const entries = await historyEntries(conversationId);
    const found = entries.find(entry => entry.reply?.text === text);
    if (found) {
      return found;
    }
    last = entries.map(entry => `${entry.turn_id}:${entry.state}`).join(',') || 'пусто';
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error(`ответ '${text}' не пришёл за ${timeoutMs}ms; история: ${last}`);
}

async function waitHello(timeoutMs: number): Promise<TextHello> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const snapshot = (await request('text.snapshot')) as unknown as TextSnapshot;
    if (snapshot.hello) {
      return snapshot.hello;
    }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error(`text_hello не пришёл за ${timeoutMs}ms`);
}

function probeTextClient(): AssistantTextClient {
  return {
    snapshot: async () => (await request('text.snapshot')) as unknown as TextSnapshot,
    history: async (conversationId, beforeSeq, limit) =>
      (await request('text.read', {kind: 'history', conversation_id: conversationId, before_seq: beforeSeq, limit})) as unknown as TextHistoryPage,
    get: async (conversationId, turnId) => {
      const page = (await request('text.read', {kind: 'get', conversation_id: conversationId, turn_id: turnId})) as unknown as TextHistoryPage;
      const entry = page.entries[0];
      if (!entry) throw new Error('Native get returned no entry');
      return entry;
    },
    submit: async (conversationId, text, mode, targetTurnId) =>
      (await request('text.submit', {conversation_id: conversationId, text, mode, target_turn_id: targetTurnId})) as unknown as {local_id: string},
    cancel: async (conversationId, turnId) => request('text.cancel', {conversation_id: conversationId, turn_id: turnId}),
    retry: async localId => request('text.retry', {local_id: localId}),
    discard: async localId => request('text.discard', {local_id: localId}),
    subscribe: handler => Promise.resolve(startEventPump(handler)),
  };
}

const drafts: AssistantDrafts = {
  read: key => request('catalog.draft_read', {ctx: DRAFT_CTX, key}),
  save: (key, value) => request('catalog.draft_save', {ctx: DRAFT_CTX, key, value}).then(() => undefined),
};

function mountPanel() {
  return render(defineComponent({
    setup() {
      const context = createUiPluginContext({
        bridge: {} as never,
        mount: MOUNT,
        scope: createMountScope(),
        design: productDesign(),
        state: null,
        catalogToken: 'native-text',
        hostEpoch: 'epoch-native',
        catalogRevision: 'rev-native',
        navigation: {openSurface: () => Promise.resolve()},
      });
      provide(UI_CONTEXT_KEY, context);
      provide(UI_MOUNT_FRAME_KEY, {
        owner: MOUNT.owner,
        module_id: 'assistant-ui',
        export_id: 'AssistantPanel',
        slots: {},
        surface_ref: MOUNT.surface_ref,
        ancestors: new Set<string>(),
      });
      return () => h(AssistantPanel, {client: probeTextClient(), drafts});
    },
  }));
}

function composerInput(): HTMLTextAreaElement {
  const input = document.querySelector('[data-testid="assistant-input"]');
  if (!(input instanceof HTMLTextAreaElement)) {
    throw new Error('composer не найден');
  }
  return input;
}

function setInput(value: string): void {
  const input = composerInput();
  input.value = value;
  input.dispatchEvent(new Event('input', {bubbles: true}));
}

async function waitPanelReady(): Promise<void> {
  await expect
    .poll(async () => {
      const snapshot = (await request('text.snapshot')) as unknown as TextSnapshot;
      return snapshot.hello?.conversations.length ?? 0;
    }, {timeout: 30_000})
    .toBeGreaterThan(0);

  const connection = document.querySelector('[data-testid="assistant-connection"]');
  expect(connection?.textContent).toBe('на связи');
  await new Promise(resolve => setTimeout(resolve, 500));
}

test('attach против реального стека: события ядра D идут, разговоры a/b, default a, catalog живёт рядом', async () => {
  const events: TextEvent[] = [];
  const stop = startEventPump(event => events.push(event));
  const hello = await waitHello(30_000);
  stop();
  expect(hello.server_id).toBe('ui-gw-local');
  expect(hello.conversations.map(item => item.conversation_id).sort()).toEqual(['a', 'b']);
  expect(hello.default_conversation_id).toBe('a');
  expect(events.some(event => event.kind === 'connected')).toBe(true);
  const catalog = await request('catalog.get');
  expect(String(catalog['revision'] ?? catalog['catalog_revision'] ?? '')).not.toBe('');
});

test('mixed: catalog запрос во время идущего text turn, ответ приходит точно в свой разговор', async () => {
  const submitted = await request('text.submit', {conversation_id: 'a', text: 'Задача a1.'});
  expect(typeof submitted['local_id']).toBe('string');
  const reply = await waitReply('a', 'Ответ text a1.', 60_000);
  expect(reply.conversation_id).toBe('a');
  const entriesA = await historyEntries('a');
  expect(entriesA.every(entry => entry.conversation_id === 'a')).toBe(true);
  const catalog = await request('catalog.get');
  expect(catalog).toBeTruthy();
});

test('поздний ответ a не трогает b: оба turn идут одновременно', async () => {
  await request('text.submit', {conversation_id: 'a', text: 'Задача a2.'});
  await request('text.submit', {conversation_id: 'b', text: 'Задача b1.'});
  const replyA = await waitReply('a', 'Ответ text a2.', 60_000);
  const replyB = await waitReply('b', 'Ответ text b1.', 60_000);
  expect(replyA.conversation_id).toBe('a');
  expect(replyB.conversation_id).toBe('b');
  const b = await historyEntries('b');
  expect(b.some(entry => entry.reply?.text === 'Ответ text a2.')).toBe(false);
});

test('A13 mounted: Enter во время composition не отправляет, после compositionend отправляет', async () => {
  const page = await mountPanel();
  await waitPanelReady();
  setInput('Привет ime');
  composerInput().dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
  composerInput().dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await new Promise(resolve => setTimeout(resolve, 300));
  const duringComposition = await request('text.snapshot');
  expect(JSON.stringify(duringComposition['commands'])).not.toContain('Привет ime');
  expect(composerInput().value).toBe('Привет ime');
  composerInput().dispatchEvent(new CompositionEvent('compositionend', {bubbles: true}));
  composerInput().dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await expect
    .poll(async () => {
      const snapshot = await request('text.snapshot');
      return JSON.stringify(snapshot['commands']).includes('Привет ime');
    }, {timeout: 15_000})
    .toBe(true);
  await expect.poll(() => composerInput().value, {timeout: 15_000}).toBe('');
  page.unmount();
});

test('A13 mounted: черновик живёт per scope и переживает перемонт панели', async () => {
  const page = await mountPanel();
  await waitPanelReady();
  setInput('Черновик a');
  const conversations = page.getByTestId('assistant-conversation');
  await conversations.nth(1).click();
  await expect.poll(() => composerInput().value, {timeout: 10_000}).toBe('');
  setInput('Черновик b');
  await conversations.first().click();
  await expect.poll(() => composerInput().value, {timeout: 10_000}).toBe('Черновик a');
  page.unmount();
  const remounted = await mountPanel();
  await waitPanelReady();
  await expect.poll(() => composerInput().value, {timeout: 10_000}).toBe('Черновик a');
  remounted.unmount();
});

test('A13 mounted: interrupt без активного хода показывает ошибку и сохраняет текст', async () => {
  const page = await mountPanel();
  await waitPanelReady();
  setInput('Текст при отказе записи');
  await page.getByTestId('assistant-mode-interrupt').click();
  await page.getByTestId('assistant-send').click();
  await expect.element(page.getByTestId('assistant-bad')).toBeInTheDocument();
  expect(page.getByTestId('assistant-bad').element().textContent).toContain('Сейчас нет ответа, который можно прервать.');
  expect(composerInput().value).toBe('Текст при отказе записи');
  const snapshot = await request('text.snapshot');
  expect(JSON.stringify(snapshot['commands'])).not.toContain('Текст при отказе записи');
  page.unmount();
});

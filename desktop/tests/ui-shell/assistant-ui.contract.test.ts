import {describe, expect, it} from 'vitest';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {activeTurnOf, draftScopeKey, mergeTurns, outboxActions, queuedTurnOf, receiptTurnId, shouldSend} from '../../../plugins/assistant/frontend/src/panel';
import {nativeTextClient, validateTextTriggerV2, type TextEntry, type TextOutboxCommand} from '../../../plugins/assistant/frontend/src/text';

const entry = (over: Partial<TextEntry> & {turn_id: string; conversation_id?: string}): TextEntry => ({
  conversation_id: over.conversation_id ?? 'a',
  turn_id: over.turn_id,
  accepted_seq: over.accepted_seq ?? 1,
  execution_seq: null,
  state: over.state ?? 'answered',
  cancel_requested: over.cancel_requested ?? false,
  trigger: over.trigger ?? {kind: 'user_input', input_id: `in-${over.turn_id}`, text: 'Текст ввода'},
  reply: over.reply ?? null,
  error: over.error ?? null,
});

const command = (over: Partial<TextOutboxCommand>): TextOutboxCommand => ({
  local_id: over.local_id ?? 'l1',
  local_seq: over.local_seq ?? 1,
  server_id: 'srv',
  mutation: over.mutation ?? {op: 'submit', conversation_id: 'a', input_id: 'in-1', text: 'Текст', mode: 'queued'},
  state: over.state ?? 'pending',
  receipt: over.receipt ?? null,
  error: over.error ?? null,
});

describe('panel d4 logic', () => {
  it('sends on Enter only outside IME composition and without Shift', () => {
    expect(shouldSend(false, false)).toBe(true);
    expect(shouldSend(true, false)).toBe(false);
    expect(shouldSend(false, true)).toBe(false);
  });

  it('keeps conversations separate: late answer of a does not touch b', () => {
    const entries = [
      entry({turn_id: 't-a1', conversation_id: 'a', state: 'answered', reply: {reply_id: 'r-a1', text: 'Ответ a1', handoff: 'accepted'}}),
      entry({turn_id: 't-b1', conversation_id: 'b', state: 'running'}),
    ];
    const a = mergeTurns(entries, [], 'a');
    const b = mergeTurns(entries, [], 'b');
    expect(a).toHaveLength(1);
    expect(a[0]?.reply).toBe('Ответ a1');
    expect(b).toHaveLength(1);
    expect(b[0]?.state).toBe('running');
    expect(b[0]?.reply).toBeNull();
  });

  it('shows queued composer default and explicit interrupt of the exact active turn', () => {
    const entries = [
      entry({turn_id: 't-1', state: 'running', accepted_seq: 2}),
      entry({turn_id: 't-2', state: 'running', accepted_seq: 1}),
      entry({turn_id: 't-3', state: 'queued', accepted_seq: 3}),
    ];
    expect(activeTurnOf(entries)?.turn_id).toBe('t-2');
    expect(queuedTurnOf(entries)?.turn_id).toBe('t-3');
  });

  it('resolves own text by turn and input id and keeps pending outbox rows', () => {
    const entries = [entry({turn_id: 't-1', state: 'answered', reply: {reply_id: 'r-1', text: 'Ответ', handoff: 'accepted'}})];
    const commands = [
      command({local_id: 'l1', state: 'confirmed', receipt: {turn_id: 't-1'}}),
      command({local_id: 'l2', state: 'pending', mutation: {op: 'submit', conversation_id: 'a', input_id: 'in-9', text: 'Ещё', mode: 'queued'}}),
      command({local_id: 'l3', state: 'blocked', mutation: {op: 'submit', conversation_id: 'a', input_id: 'in-8', text: 'Застряло', mode: 'queued'}, error: 'нет связи'}),
    ];
    const messages = mergeTurns(entries, commands, 'a');
    expect(messages).toHaveLength(3);
    expect(messages[2]?.error).toBe('нет связи');
    expect(messages[0]?.text).toBe('Текст');
    expect(messages[0]?.reply).toBe('Ответ');
    expect(messages[1]?.state).toBe('pending');
    expect(messages[1]?.text).toBe('Ещё');
    expect(messages[2]?.localId).toBe('l3');
    expect(outboxActions('blocked')).toEqual(['retry', 'discard']);
    expect(outboxActions('pending')).toEqual([]);
  });

  it('never duplicates a turn covered by history after reconnect', () => {
    const entries = [entry({turn_id: 't-1', state: 'queued'})];
    const commands = [command({local_id: 'l1', state: 'confirmed', receipt: {turn_id: 't-1'}, mutation: {op: 'submit', conversation_id: 'a', input_id: 'in-1', text: 'В', mode: 'queued'}})];
    const messages = mergeTurns(entries, commands, 'a');
    expect(messages).toHaveLength(1);
    expect(messages[0]?.turnId).toBe('t-1');
    expect(messages[0]?.text).toBe('В');
    expect(messages[0]?.localId).toBeNull();
  });

  it('reads the actual wire DTO: reply_id/text/handoff and trigger text, one row per turn', () => {
    const entries = [
      entry({
        turn_id: 'a1',
        state: 'answered',
        trigger: {kind: 'user_input', input_id: 'in-1', text: 'Задача a1.'},
        reply: {reply_id: 'reply-a1', text: 'Ответ на a1.', handoff: 'accepted'},
      }),
    ];
    const messages = mergeTurns(entries, [], 'a');
    expect(messages).toHaveLength(1);
    expect(messages[0]?.mine).toBe(true);
    expect(messages[0]?.text).toBe('Задача a1.');
    expect(messages[0]?.reply).toBe('Ответ на a1.');
    expect(messages[0]?.localId).toBeNull();
  });

  it('keeps own text and reply while the confirmed outbox row is still present', () => {
    const entries = [
      entry({
        turn_id: 'a1',
        state: 'answered',
        trigger: {kind: 'user_input', input_id: 'in-1', text: 'Задача a1.'},
        reply: {reply_id: 'reply-a1', text: 'Ответ на a1.', handoff: 'accepted'},
      }),
    ];
    const commands = [command({state: 'confirmed', receipt: {turn_id: 'a1'}, mutation: {op: 'submit', conversation_id: 'a', input_id: 'in-1', text: 'Задача a1.', mode: 'queued'}})];
    const messages = mergeTurns(entries, commands, 'a');
    expect(messages).toHaveLength(1);
    expect(messages[0]?.text).toBe('Задача a1.');
    expect(messages[0]?.reply).toBe('Ответ на a1.');
  });

  it('shows a pending outbox input without an entry as its own row', () => {
    const commands = [command({local_id: 'l9', state: 'pending', mutation: {op: 'submit', conversation_id: 'a', input_id: 'in-9', text: 'Ещё ввод', mode: 'queued'}})];
    const messages = mergeTurns([], commands, 'a');
    expect(messages).toHaveLength(1);
    expect(messages[0]?.localId).toBe('l9');
    expect(messages[0]?.text).toBe('Ещё ввод');
    expect(messages[0]?.reply).toBeNull();
  });

  it('shows the reply of an event-triggered turn without input text', () => {
    const entries = [
      entry({
        turn_id: 'w1',
        trigger: {kind: 'programmatic', event_kind: 'work_result', payload: {}, event_id: 'work:work_1:result_1', source_ref: '{"result_id":"result_1","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","work_ref":{"provider_instance_id":"work","work_id":"work_1"}}'},
        reply: {reply_id: 'reply-w1', text: 'Ответ по событию', handoff: 'accepted'},
      }),
    ];
    const messages = mergeTurns(entries, [], 'a');
    expect(messages).toHaveLength(1);
    expect(messages[0]?.mine).toBe(false);
    expect(messages[0]?.text).toBeNull();
    expect(messages[0]?.reply).toBe('Ответ по событию');
  });

  it('reads receipt turn id and scopes drafts per conversation', () => {
    expect(receiptTurnId({turn_id: 't-7'})).toBe('t-7');
    expect(receiptTurnId(null)).toBeNull();
    expect(draftScopeKey('a')).toBe('assistant:a');
    expect(draftScopeKey('b')).not.toBe(draftScopeKey('a'));
  });

  it('keeps a work event distinct from a pending input with the same source id', () => {
    const entries = [entry({
      turn_id: 'reaction',
      trigger: {kind: 'programmatic', event_kind: 'work_result', payload: {}, event_id: 'work:work_1:result_1', source_ref: '{"result_id":"result_1","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","work_ref":{"provider_instance_id":"work","work_id":"work_1"}}'},
      reply: {reply_id: 'reply-reaction', text: 'Работа закончена', handoff: 'accepted'},
    })];
    const pending = command({mutation: {op: 'submit', conversation_id: 'a', input_id: 'work:work_1:result_1', text: 'Текст', mode: 'queued'}});
    const messages = mergeTurns(entries, [pending], 'a');
    expect(messages).toHaveLength(2);
    expect(messages[0]).toMatchObject({mine: false, text: null, reply: 'Работа закончена', localId: null});
    expect(messages[1]).toMatchObject({mine: true, text: 'Текст', localId: 'l1'});
  });

  it('shows a saved failure from the actual text error object', () => {
    const messages = mergeTurns([entry({turn_id: 'failed', state: 'failed', error: {code: 'failed', message: 'ход завершился с ошибкой'}})], [], 'a');
    expect(messages[0]?.error).toBe('ход завершился с ошибкой');
  });

  it('declares exactly one panel surface and vue 3.5 peer', () => {
    const pkg = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../plugins/assistant/frontend/package.json'), 'utf8')) as {
      name: string;
      version: string;
      peerDependencies: {vue: string};
      serafima_ui: {native_min_version: string; remote_manifest_schema: string};
    };
    expect(pkg.name).toBe('@serafima/assistant-ui');
    expect(pkg.version).toBe('0.1.4');
    expect(pkg.serafima_ui).toEqual({native_min_version:'0.1.3',remote_manifest_schema:'serafima.remote-product/2'});
    expect(pkg.peerDependencies.vue).toBe('>=3.5.0 <3.6.0');
    const source = readFileSync(resolve(import.meta.dirname, '../../../plugins/assistant/frontend/src/index.ts'), 'utf8');
    expect(source).toContain("module_id: 'assistant-ui'");
    expect(source.match(/kind: 'ui.surface'/g)).toHaveLength(1);
    expect(source).toContain("local_id: 'assistant_panel'");
  });

  it('pins bundled Markdown dependencies and ships their full license notices', () => {
    const root = resolve(import.meta.dirname, '../../../plugins/assistant/frontend');
    const pkg = JSON.parse(readFileSync(resolve(root, 'package.json'), 'utf8'));
    expect(pkg.devDependencies.marked).toBe('18.2.0');
    expect(pkg.devDependencies.dompurify).toBe('3.4.17');
    expect(pkg.files).toContain('licenses');
    const marked = readFileSync(resolve(root, 'licenses/marked-18.2.0.txt'), 'utf8');
    expect(marked).toContain(readFileSync(resolve(import.meta.dirname, '../../node_modules/marked/LICENSE'), 'utf8'));
    const dompurify = readFileSync(resolve(root, 'licenses/dompurify-3.4.17.txt'), 'utf8');
    expect(dompurify).toContain('Copyright (c) Cure53 and other contributors');
    expect(dompurify).toContain('Apache-2.0 license option');
    expect(dompurify).toContain(readFileSync(resolve(import.meta.dirname, '../../node_modules/dompurify/LICENSE'), 'utf8').trim());
  });
});


describe('programmatic text v2 transport bounds', () => {
  const valid = {kind: 'programmatic', event_id: 'opaque:1', source_ref: 'opaque:source', event_kind: 'future.kind', payload: {goal: 'Проверить проект'}};

  it('accepts the shared Python and Rust vectors without business-specific parsing', () => {
    const fixture = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../platform/sdk/packages/plugin-sdk/tests/fixtures/text-v2-vectors.json'), 'utf8')) as {cases: Array<{id: string; valid: boolean; trigger: unknown}>};
    for (const vector of fixture.cases) {
      if (vector.valid) expect(validateTextTriggerV2(vector.trigger), vector.id).toEqual(vector.trigger);
      else expect(() => validateTextTriggerV2(vector.trigger), vector.id).toThrow();
    }
  });

  it('counts UTF-8 string values and keys independently of numeric serialization', () => {
    for (const [field, count] of [['event_id', 512], ['source_ref', 2048], ['event_kind', 128]] as const) {
      expect(validateTextTriggerV2({...valid, [field]: 'я'.repeat(count)})).toBeDefined();
      expect(() => validateTextTriggerV2({...valid, [field]: 'я'.repeat(count + 1)})).toThrow();
    }
    expect(validateTextTriggerV2({...valid, payload: {v: 'x'.repeat(65535)}})).toBeDefined();
    expect(() => validateTextTriggerV2({...valid, payload: {v: 'x'.repeat(65536)}})).toThrow();
    expect(validateTextTriggerV2({...valid, payload: {v: '\0'.repeat(11000)}})).toBeDefined();
    expect(validateTextTriggerV2({...valid, payload: {'я': 'я'.repeat(32767)}})).toBeDefined();
    expect(() => validateTextTriggerV2({...valid, payload: {'я': 'я'.repeat(32768)}})).toThrow();
    expect(() => validateTextTriggerV2({...valid, source_ref: '\ud800'})).toThrow();
    expect(() => validateTextTriggerV2({...valid, payload: {v: '\udfff'}})).toThrow();
  });

  it('rejects deep, unsafe and non-JSON payloads while allowing finite fractional values', () => {
    function nested(depth: number): unknown {let value: unknown = null; for (let i = 0; i < depth; i++) value = {v: value}; return value;}
    expect(validateTextTriggerV2({...valid, payload: nested(16)})).toBeDefined();
    expect(() => validateTextTriggerV2({...valid, payload: nested(17)})).toThrow();
    for (const value of [NaN, Infinity, -Infinity, 2 ** 53, -(2 ** 53), undefined, () => null, new Date()]) {
      expect(() => validateTextTriggerV2({...valid, payload: {value}})).toThrow();
    }
    expect(validateTextTriggerV2({...valid, payload: {n: 1.5, i: Number.MAX_SAFE_INTEGER}})).toBeDefined();
    expect(validateTextTriggerV2({...valid, payload: {v: Array(4094).fill(0)}})).toBeDefined();
    expect(() => validateTextTriggerV2({...valid, payload: {v: Array(4095).fill(0)}})).toThrow();
  });

  it('validates native get and history pages before exposing their triggers', async () => {
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, '__TAURI__');
    const calls: Array<[string, unknown]> = [];
    let trigger: unknown = valid;
    Object.defineProperty(globalThis, '__TAURI__', {configurable: true, value: {
      core: {invoke: async (command: string, args: unknown) => {calls.push([command, args]); return {entries: [{...entry({turn_id: 't'}), trigger}], next_before_seq: null};}},
      event: {listen: async () => () => undefined},
    }});
    try {
      const client = nativeTextClient();
      expect((await client.get('a', 't')).trigger).toEqual(valid);
      expect((await client.history('a', null, 10)).entries[0]?.trigger).toEqual(valid);
      trigger = {...valid, accepted_result_ref: {}};
      await expect(client.history('a', null, 10)).rejects.toThrow();
      await expect(client.get('a', 't')).rejects.toThrow();
      expect(calls[0]).toEqual(['ui_text_read', {kind: 'get', conversationId: 'a', turnId: 't', beforeSeq: null, limit: null}]);
    } finally {
      if (descriptor) Object.defineProperty(globalThis, '__TAURI__', descriptor);
      else Reflect.deleteProperty(globalThis, '__TAURI__');
    }
  });
});

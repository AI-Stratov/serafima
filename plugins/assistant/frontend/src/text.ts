
import {UiSdkError, type JsonObject} from '@serafima/ui-sdk';
import type {ModelRef} from './models';

export interface TextConversation {
  readonly conversation_id: string;
  readonly title: string;
}

export interface TextHello {
  readonly server_id: string;
  readonly conversations: readonly TextConversation[];
  readonly default_conversation_id: string;
}

export interface TextOutboxCommand {
  readonly local_id: string;
  readonly local_seq: number;
  readonly server_id: string;
  readonly mutation: JsonObject;
  readonly state: 'pending' | 'confirmed' | 'blocked';
  readonly receipt: unknown;
  readonly error: string | null;
}

export interface TextSnapshot {
  readonly cursor: number;
  readonly connected: boolean;
  readonly hello: TextHello | null;
  readonly remembered_directory?: TextHello | null;
  readonly commands: readonly TextOutboxCommand[];
  readonly directory_refresh_supported?: boolean;
  readonly conversation_provider_instance_id?: string | null;
}

export type TextTrigger =
  | {readonly kind: 'user_input'; readonly input_id: string; readonly text: string}
  | {readonly kind: 'programmatic'; readonly event_id: string; readonly source_ref: string; readonly event_kind: string; readonly payload: JsonObject};

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) &&
    (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null);
}

function exact(value: Record<string, unknown>, keys: readonly string[]): void {
  if (Object.keys(value).length !== keys.length || keys.some(key => !Object.hasOwn(value, key))) {
    throw new Error('Invalid text trigger fields');
  }
}

function utf8Bytes(value: string): number {
  for (const character of value) {
    const point = character.codePointAt(0)!;
    if (point >= 0xd800 && point <= 0xdfff) throw new Error('Invalid UTF-8 text');
  }
  return new TextEncoder().encode(value).length;
}

function bounded(value: unknown, maximum: number): void {
  if (typeof value !== 'string' || !value.trim() || utf8Bytes(value) > maximum) {
    throw new Error('Text trigger string exceeds the protocol bound');
  }
}

function payloadJson(value: unknown, depth = 0, budget = {nodes: 0, stringBytes: 0}): void {
  if (depth > 16 || ++budget.nodes > 4096) throw new Error('Text payload exceeds the protocol complexity');
  function string(value: string): void {
    budget.stringBytes += utf8Bytes(value);
    if (budget.stringBytes > 65536) throw new Error('Text payload exceeds the protocol string budget');
  }
  if (value === null || typeof value === 'boolean') return;
  if (typeof value === 'string') {string(value); return;}
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || (Number.isInteger(value) && !Number.isSafeInteger(value))) {
      throw new Error('Invalid text payload number');
    }
    return;
  }
  if (Array.isArray(value)) {for (const item of value) payloadJson(item, depth + 1, budget); return;}
  if (object(value)) {
    for (const [key, item] of Object.entries(value)) {string(key); payloadJson(item, depth + 1, budget);}
    return;
  }
  throw new Error('Text payload must be JSON');
}

export function validateTextTriggerV2(value: unknown): TextTrigger {
  if (!object(value)) throw new Error('Text trigger must be an object');
  if (value['kind'] === 'user_input') {
    exact(value, ['kind', 'input_id', 'text']);
    if (typeof value['input_id'] !== 'string' || !value['input_id'].trim() || (typeof value['text'] !== 'string' || !value['text'].trim())) {
      throw new Error('Invalid user input trigger');
    }
  } else {
    exact(value, ['kind', 'event_id', 'source_ref', 'event_kind', 'payload']);
    if (value['kind'] !== 'programmatic') throw new Error('Invalid text trigger kind');
    bounded(value['event_id'], 1024);
    bounded(value['source_ref'], 4096);
    bounded(value['event_kind'], 256);
    if (!object(value['payload'])) throw new Error('Text payload must be an object');
    payloadJson(value['payload']);
  }
  return value as TextTrigger;
}

function historyPage(value: unknown): TextHistoryPage {
  const page = value as TextHistoryPage;
  return {...page, entries: page.entries.map(entry => ({...entry, trigger: validateTextTriggerV2(entry.trigger)}))};
}

export interface TextEntry {
  readonly conversation_id: string;
  readonly turn_id: string;
  readonly accepted_seq: number;
  readonly execution_seq: number | null;
  readonly state: string;
  readonly cancel_requested: boolean;
  readonly trigger: TextTrigger;
  readonly reply: {readonly reply_id: string; readonly text: string; readonly handoff: string} | null;
  readonly error: {readonly code: string; readonly message: string} | null;
}

export interface TextHistoryPage {
  readonly entries: readonly TextEntry[];
  readonly next_before_seq: number | null;
}

export interface AssistantDrafts {
  read(key: JsonObject): Promise<unknown>;
  save(key: JsonObject, value: unknown): Promise<void>;
}

export interface TextEvent {
  readonly seq: number;
  readonly kind: string;
  readonly gap?: number;
  readonly local_id?: string;
  readonly reason?: string;
}

export interface AssistantTextClient {
  snapshot(): Promise<TextSnapshot>;
  refreshDirectory?(): Promise<TextSnapshot>;
  get(conversationId: string, turnId: string): Promise<TextEntry>;
  history(conversationId: string, beforeSeq: number | null, limit: number): Promise<TextHistoryPage>;
  submit(conversationId: string, text: string, mode: 'queued' | 'interrupt', targetTurnId: string | null, options?: {operationKey?: string; modelRef?: ModelRef}): Promise<{local_id: string}>;
  cancel(conversationId: string, turnId: string): Promise<unknown>;
  retry(localId: string): Promise<unknown>;
  discard(localId: string): Promise<unknown>;

  subscribe(handler: (event: TextEvent) => void): Promise<() => void>;
}

interface TauriWindow {
  readonly __TAURI__?: {
    readonly core: {readonly invoke: (command: string, args?: Record<string, unknown>) => Promise<unknown>};
    readonly event: {readonly listen: (event: string, handler: (event: {readonly payload: unknown}) => void) => Promise<() => void>};
  };
}

export function nativeTextClient(): AssistantTextClient {
  const tauri = (globalThis as unknown as TauriWindow).__TAURI__;
  if (!tauri) {
    throw new Error('Tauri environment is not available');
  }
  const invoke = tauri.core.invoke;
  return {
    snapshot: () => invoke('ui_text_snapshot') as Promise<TextSnapshot>,
    refreshDirectory: () => invoke('ui_text_directory_refresh') as Promise<TextSnapshot>,
    get: async (conversationId, turnId) => {
      const page = historyPage(await invoke('ui_text_read', {kind: 'get', conversationId, turnId, beforeSeq: null, limit: null}));
      const entry = page.entries[0];
      if (!entry) throw new Error('Text entry is missing');
      return entry;
    },
    history: (conversationId, beforeSeq, limit) =>
      invoke('ui_text_read', {kind: 'history', conversationId, turnId: null, beforeSeq, limit: Math.min(limit, 10)}).then(historyPage),
    submit: async (conversationId, text, mode, targetTurnId, options) => {
      try {return await invoke('ui_text_submit', {conversationId, text, mode, targetTurnId, ...(options?.operationKey ? {operationKey: options.operationKey} : {}), ...(options?.modelRef ? {modelRef: options.modelRef} : {})}) as {local_id: string};}
      catch (reason) {
        if (object(reason) && typeof reason['code'] === 'string') throw new UiSdkError(reason['code'], typeof reason['message'] === 'string' ? reason['message'] : 'Отправка не подтверждена.');
        throw reason;
      }
    },
    cancel: (conversationId, turnId) => invoke('ui_text_cancel', {conversationId, turnId}),
    retry: localId => invoke('ui_text_retry', {localId}),
    discard: localId => invoke('ui_text_discard', {localId}),
    subscribe: async handler => tauri.event.listen('ui://text-event', event => handler(event.payload as TextEvent)),
  };
}

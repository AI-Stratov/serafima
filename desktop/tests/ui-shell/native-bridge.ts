import {commands} from 'vitest/browser';
import type {JsonObject, JsonValue, UiBridge, UiBridgeContext, UiCatalog, UiCommandStatus, UiDraftKey, UiDocsReadInput} from '@serafima/ui-sdk';

declare module 'vitest/browser' {
  interface BrowserCommands {
    nativeRequest(method: string, input: Record<string, unknown>): Promise<{ok: boolean; result?: unknown; error?: {code: string; message: string}}>;
    nativeEvents(stream: string, cursor: number, limit: number): Promise<{ok: boolean; result?: unknown; error?: {code: string; message: string}}>;
  }
}

type ProbeResponse = {ok: boolean; result?: unknown; error?: {code: string; message: string}};

async function call(method: string, input: Record<string, unknown>): Promise<unknown> {
  const response = (await commands.nativeRequest(method, input)) as ProbeResponse;
  if (!response.ok) {
    throw new Error(`${response.error?.code ?? 'probe_error'}: ${response.error?.message ?? 'нет описания'}`);
  }
  return response.result;
}

export function nativeBridge(): UiBridge {
  return {
    catalogGet: async (): Promise<UiCatalog> => (await call('catalog.get', {})) as UiCatalog,
    query: (ctx: UiBridgeContext, queryId: string, input: JsonObject): Promise<JsonValue> =>
      call('catalog.query', {ctx, query_id: queryId, input}) as Promise<JsonValue>,
    command: (ctx: UiBridgeContext, commandId: string, input: JsonObject, expectedRevision: string | null): Promise<UiCommandStatus> =>
      call('catalog.command', {ctx, command_id: commandId, input, expected_resource_revision: expectedRevision}) as Promise<UiCommandStatus>,
    commandStatus: (ctx: UiBridgeContext, operationId: string): Promise<UiCommandStatus> =>
      call('catalog.command_status', {ctx, operation_id: operationId}) as Promise<UiCommandStatus>,
    retryCommand: (ctx: UiBridgeContext, operationId: string): Promise<UiCommandStatus> =>
      call('catalog.command_retry', {ctx, operation_id: operationId}) as Promise<UiCommandStatus>,
    docsRead: (ctx: UiBridgeContext, input: UiDocsReadInput): Promise<JsonValue> =>
      call('catalog.docs_read', {ctx, doc_id: input.doc_id, section_id: input.section_id}) as Promise<JsonValue>,
    draftRead: (ctx: UiBridgeContext, key: UiDraftKey): Promise<JsonValue | null> =>
      call('catalog.draft_read', {ctx, key}) as Promise<JsonValue | null>,
    draftSave: (ctx: UiBridgeContext, key: UiDraftKey, value: JsonValue): Promise<void> =>
      call('catalog.draft_save', {ctx, key, value}) as Promise<void>,
    draftDelete: (ctx: UiBridgeContext, key: UiDraftKey): Promise<void> =>
      call('catalog.draft_delete', {ctx, key}) as Promise<void>,
    openSurface: () => Promise.reject(new Error('openSurface не поддержан в native suite')),
  };
}

export interface AttachedSession {
  bridge: UiBridge;
  catalog: UiCatalog;
  cursor: number;
}

export async function attachNative(windowId: string): Promise<AttachedSession> {
  const attached = (await commands.nativeRequest('bridge.attach', {stream: 'catalog', window: windowId})) as ProbeResponse & {
    result?: {snapshot: UiCatalog; revision: string; cursor: number};
  };
  if (!attached.ok || !attached.result) {
    throw new Error(`attach failed: ${attached.error?.code ?? 'unknown'}: ${attached.error?.message ?? ''}`);
  }
  return {bridge: nativeBridge(), catalog: attached.result.snapshot, cursor: attached.result.cursor};
}

export async function drainNative(stream: string, cursor: number, limit = 50): Promise<{events: unknown[]; cursor: number}> {
  const drained = (await commands.nativeEvents(stream, cursor, limit)) as ProbeResponse & {result?: {events: unknown[]; cursor: number}};
  if (!drained.ok || !drained.result) {
    throw new Error(`events failed: ${drained.error?.code ?? 'unknown'}: ${drained.error?.message ?? ''}`);
  }
  return drained.result;
}

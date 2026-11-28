import type {UiBridge, UiBridgeContext, UiCatalog, UiCommandStatus, UiDraftKey, UiDocsReadInput, UiBridgeOpenRequest, JsonValue, JsonObject} from '@serafima/ui-sdk';
import {UiSdkError} from '@serafima/ui-sdk';
import {parseNativeVersion} from './nativeCompatibility';

interface TauriInvoke {
  (command: string, args?: Record<string, unknown>): Promise<unknown>;
}

interface TauriApi {
  readonly core: {readonly invoke: TauriInvoke};
  readonly event: {
    readonly listen: (event: string, handler: (event: {readonly payload: unknown}) => void) => Promise<() => void>;
  };
}

interface TauriWindow {
  readonly __TAURI__?: TauriApi;
}

export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && Boolean((window as unknown as TauriWindow).__TAURI__);
}

function api(): TauriApi {
  const tauri = (window as unknown as TauriWindow).__TAURI__;
  if (!tauri) {
    throw new UiSdkError('native_unavailable', 'Tauri environment is not available');
  }
  return tauri;
}

async function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  let raw: unknown;
  try {
    raw = await api().core.invoke(command, args);
  } catch (reason) {
    if (typeof reason === 'object' && reason !== null && 'code' in reason) {
      const error = reason as {code: string; message: string};
      throw new UiSdkError(error.code, error.message);
    }
    throw new UiSdkError('invoke_failed', String(reason));
  }
  return raw as T;
}

interface NativeCommandStatus {
  readonly operation_id: string;
  readonly status: string;
  readonly receipt: unknown;
  readonly error: string | null;
}

function toStatus(value: NativeCommandStatus): UiCommandStatus {
  if (value.status !== 'pending' && value.status !== 'known' && value.status !== 'unknown' && value.status !== 'blocked') {
    throw new UiSdkError('bad_response', `unknown command status ${value.status}`);
  }
  return {
    operation_id: value.operation_id,
    status: value.status,
    receipt: (value.receipt ?? null) as UiCommandStatus['receipt'],
    error: value.error,
  };
}

export function productBridge(): UiBridge {
  const invoke = call;
  return {
    credentialCommand: (ctx, operation, input) => invoke<JsonObject>('ui_credential_command', {ctx, operation, input}),
    catalogGet: () => invoke<UiCatalog>('ui_catalog_get'),
    query: (ctx: UiBridgeContext, queryId: string, input: JsonObject) =>
      invoke('ui_query', {ctx, queryId, input}),
    command: (ctx: UiBridgeContext, commandId: string, input: JsonObject, expectedRevision: string | null, options) =>
      invoke<NativeCommandStatus>('ui_command', {
        ctx,
        commandId,
        input,
        expectedResourceRevision: expectedRevision,
        ...(options?.operationKey ? {operationKey: options.operationKey} : {}),
      }).then(toStatus),
    commandStatus: (ctx: UiBridgeContext, operationId: string) =>
      invoke<NativeCommandStatus>('ui_command_status', {ctx, operationId}).then(toStatus),
    retryCommand: (ctx: UiBridgeContext, operationId: string) =>
      invoke<NativeCommandStatus>('ui_command_retry', {ctx, operationId}).then(toStatus),
    docsRead: (ctx: UiBridgeContext, input: UiDocsReadInput) =>
      invoke('ui_docs_read', {ctx, docId: input.doc_id, sectionId: input.section_id}),
    draftRead: (ctx: UiBridgeContext, key: UiDraftKey) =>
      invoke<{value: JsonValue} | null>('ui_draft_read', {ctx, key}).then(entry => entry?.value ?? null),
    draftSave: (ctx: UiBridgeContext, key: UiDraftKey, value: JsonValue) =>
      invoke('ui_draft_save', {ctx, key, value, draftSchemaVersion: '1'}).then(() => undefined),
    draftDelete: (ctx: UiBridgeContext, key: UiDraftKey) =>
      invoke('ui_draft_delete', {ctx, key}).then(() => undefined),
    preferenceRead: (ctx, key) => invoke<JsonValue | null>('ui_preference_read', {ctx, key}),
    preferenceSave: (ctx, key, value) => invoke('ui_preference_save', {ctx, key, value}).then(() => undefined),
    openSurface: (ctx: UiBridgeContext, request: UiBridgeOpenRequest) =>
      invoke('ui_open_surface', {surface: request.surface, context: request.context}).then(() => undefined),
  };
}


export interface OpenSurfaceEvent {
  readonly surface: {readonly owner: unknown; readonly kind: string; readonly local_id: string};
  readonly context: JsonValue;
}

export async function productInfo(): Promise<Record<string, unknown>> {
  return call<Record<string, unknown>>('ui_product_info', {});
}

export async function nativeCapabilities(): Promise<{version: string; features: readonly string[]}> {
  const value = await call<unknown>('ui_native_capabilities', {});
  if (typeof value !== 'object' || value === null || !('version' in value) || typeof value.version !== 'string' || !parseNativeVersion(value.version) || !('features' in value) || !Array.isArray(value.features) || value.features.some(feature => typeof feature !== 'string')) throw new UiSdkError('native_cohort_required', 'Не удалось проверить возможности приложения.');
  return {version: value.version, features: value.features};
}

export async function onOpenSurface(handler: (request: OpenSurfaceEvent) => void): Promise<() => void> {
  return api().event.listen('ui://open-surface', event => {
    handler(event.payload as OpenSurfaceEvent);
  });
}

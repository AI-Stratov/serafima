import type {JsonObject, UiCatalog, UiCatalogDeclaration, UiCommandStatus, UiHelpRef} from '@serafima/ui-sdk';

export const SERVER_ID = 'ui-gw-local';

export interface FixtureSurface {
  readonly owner: {readonly source: 'client'; readonly instance_id: string};
  readonly localId: string;
  readonly marker: string;
}


export const FIXTURE_SURFACES: readonly FixtureSurface[] = [
  {owner: {source: 'client', instance_id: 'layout_a'}, localId: 'main', marker: '.layout'},
  {owner: {source: 'client', instance_id: 'fixture_a'}, localId: 'progress_surface', marker: '.progress-panel'},
  {owner: {source: 'client', instance_id: 'assistant_a'}, localId: 'assistant_panel', marker: '[data-testid="assistant-panel"]'},
];

const viewRefSurface = (instanceId: string, localId: string, helpRef: UiHelpRef | null = null): UiCatalogDeclaration => ({
  owner_instance_id: instanceId,
  kind: 'ui.surface',
  local_id: localId,
  payload: {title: 'Формат текста', presentation: 'route', context_contract: 'ui.empty.v1', content: {type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'settings'}}, help_ref: helpRef} as unknown as UiCatalogDeclaration['payload'],
});

const historyListSurface = (instanceId: string, localId: string): UiCatalogDeclaration => ({
  owner_instance_id: instanceId,
  kind: 'ui.surface',
  local_id: localId,
  payload: {
    title: 'История регистра',
    presentation: 'route',
    context_contract: 'ui.empty.v1',
    content: {type: 'list', title: 'История регистра', query_id: 'history', rows_field: 'changes', row_key_field: 'request_id', columns: [{field: 'case', title: 'Регистр', format: 'text'}], actions: []},
    help_ref: null,
  } as unknown as UiCatalogDeclaration['payload'],
});


export function fixtureCatalog(): UiCatalog {
  return {
    ui_api: '1',
    server_id: SERVER_ID,
    host_epoch: 'epoch-1',
    catalog_revision: 'rev-1',
    ui_catalog_revision: 'urev-1',
    instance_ids: ['ui_fixtures', 'formatter_a', 'ui_gateway'],
    declarations: [viewRefSurface('formatter_a', 'case_form_a'), historyListSurface('formatter_a', 'case_history_a')],
    k_catalog: {
      views: [{instance_id: 'formatter_a', local_id: 'settings', payload: {title: 'Настройки'}}],
      commands: [],
      settings: [],
      documents: [],
    },
    ui_queries: [],
    command_definitions: [],
    help_targets: [],
    diagnostics: [],
  };
}

export interface InvokePayload {
  readonly command: string;
  readonly args: Record<string, unknown>;
}

export type InvokeResult = {ok: true; result: unknown} | {ok: false; code: string; message: string};

const knownStatus = (operationId: string, input: JsonObject): UiCommandStatus => ({
  operation_id: operationId,
  status: 'known',
  receipt: {request_id: `req-${operationId}`, command_id: 'set_case', input, before_revision: 'r-1', resource_revision: 'r-2', changed: true, result: input},
  error: null,
});

export class FakeBridge {
  readonly calls: Array<{command: string; args: Record<string, unknown>}> = [];
  private readonly drafts = new Map<string, unknown>();
  private readonly operations = new Map<string, UiCommandStatus>();

  handle(payload: InvokePayload): InvokeResult {
    this.calls.push({command: payload.command, args: payload.args});
    try {
      return {ok: true, result: this.dispatch(payload.command, payload.args)};
    } catch (reason) {
      const error = reason as {code?: string; message?: string};
      return {ok: false, code: error.code ?? 'invoke_failed', message: error.message ?? String(reason)};
    }
  }

  private dispatch(command: string, args: Record<string, unknown>): unknown {
    switch (command) {
      case 'ui_catalog_get':
        return fixtureCatalog();
      case 'ui_query':
        return this.query(args);
      case 'ui_command':
        return this.command(args);
      case 'ui_command_status':
      case 'ui_command_retry': {
        const status = this.operations.get(String(args['operationId']));
        if (!status) {
          throw {code: 'unknown_operation', message: `no operation ${String(args['operationId'])}`};
        }
        return status;
      }
      case 'ui_docs_read':
        return {title: 'Справка', summary: 'Как пользоваться'};
      case 'ui_draft_read':
        return this.drafts.get(JSON.stringify(args['key'])) ?? null;
      case 'ui_draft_save':
        this.drafts.set(JSON.stringify(args['key']), args['value']);
        return null;
      case 'ui_draft_delete':
        this.drafts.delete(JSON.stringify(args['key']));
        return null;
      case 'ui_open_surface':
        return null;
      case 'ui_text_snapshot':
        return {cursor: 0, connected: true, hello: {server_id: SERVER_ID, conversations: [{conversation_id: 'c1', title: 'Разговор'}], default_conversation_id: 'c1'}, commands: []};
      case 'ui_text_read':
        return {entries: [], next_before_seq: null};
      case 'ui_text_submit':
        return {local_id: 'local-1'};
      case 'ui_text_cancel':
      case 'ui_text_retry':
      case 'ui_text_discard':
        return {};
      default:
        throw {code: 'unknown_command', message: `fixture bridge has no command ${command}`};
    }
  }

  private query(args: Record<string, unknown>): JsonObject {
    const queryId = String(args['queryId']);
    if (queryId === 'progress') {
      return {rows: [{id: 'g1', title: 'Этап 1', status: 'done'}, {id: 'g2', title: 'Этап 2', status: 'pending'}]};
    }
    if (queryId === 'settings') {
      return {case_text: 'upper', resource_revision: 'r-1'};
    }
    if (queryId === 'history') {
      return {changes: []};
    }
    throw {code: 'unknown_query', message: `fixture bridge has no query ${queryId}`};
  }

  private command(args: Record<string, unknown>): UiCommandStatus {
    const operationId = `op-${this.operations.size + 1}`;
    const input = (args['input'] ?? {}) as JsonObject;
    const status = knownStatus(operationId, input);
    this.operations.set(operationId, status);
    return status;
  }
}

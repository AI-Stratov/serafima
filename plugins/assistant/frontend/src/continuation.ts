import {UiSdkError, type JsonObject, type UiCommandStatus, type UiPluginContext} from '@serafima/ui-sdk';
import type {AssistantTextClient} from './text';
import {bindingOf, managedResult, modelRef, type ModelRef} from './models';

export interface ConversationRef {readonly provider_instance_id: string; readonly conversation_id: string}
export interface CommandProgress {operation_id?: string | null; operation_status?: UiCommandStatus['status'] | null}
export interface FrozenCommand extends CommandProgress {readonly operation_key: string; readonly revision: string; readonly action: JsonObject}
export interface SendIntent {
  readonly text: string;
  readonly mode: 'queued' | 'interrupt';
  readonly target_turn_id: string | null;
  readonly model_ref: ModelRef;
  readonly send_operation_key: string;
  provision: FrozenCommand | null;
  resume: FrozenCommand | null;
  resume_checked: boolean;
}
export interface ModelOperation extends CommandProgress {readonly operation_key: string; readonly resource_revision: string; readonly conversation_id: string | null; readonly model_ref: ModelRef}
export interface ComposerDraft {
  text: string;
  model_ref: ModelRef | null;
  canonical_ref: ConversationRef | null;
  continuation: SendIntent | null;
  model_operation: ModelOperation | null;
  inherited_model_pending_admission: boolean;
}

function record(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new UiSdkError('bad_draft', 'Не удалось восстановить отправку. Набранный текст сохранён.');
  return value as Record<string, unknown>;
}
function atom(value: unknown): string {
  if (typeof value !== 'string' || !value || value.length > 4096) throw new UiSdkError('bad_draft', 'Сохранённое действие повреждено.');
  return value;
}
function progress(row: Record<string, unknown>): CommandProgress {
  const status = row['operation_status'] ?? null;
  if (status !== null && !['pending', 'known', 'unknown', 'blocked'].includes(String(status))) throw new UiSdkError('bad_draft', 'Сохранённое подтверждение повреждено.');
  return {operation_id: row['operation_id'] == null ? null : atom(row['operation_id']), operation_status: status as CommandProgress['operation_status']};
}
export function trackCommand(operation: CommandProgress, status: UiCommandStatus): void {
  if (!status.operation_id || operation.operation_id && operation.operation_id !== status.operation_id) throw new UiSdkError('bad_response', 'Не удалось подтвердить прежнее действие.');
  operation.operation_id = status.operation_id; operation.operation_status = status.status;
}
export function conversationRef(value: unknown): ConversationRef {
  const row = record(value);
  return {provider_instance_id: atom(row['provider_instance_id']), conversation_id: atom(row['conversation_id'])};
}
function command(value: unknown): FrozenCommand | null {
  if (value === null) return null;
  const row = record(value);
  return {operation_key: atom(row['operation_key']), revision: atom(row['revision']), action: record(row['action']) as JsonObject, ...progress(row)};
}
export function composerDraft(value: unknown): ComposerDraft {
  if (value === null) return {text: '', model_ref: null, canonical_ref: null, continuation: null, model_operation: null, inherited_model_pending_admission: false};
  const row = record(value);
  if (typeof row['text'] !== 'string') throw new UiSdkError('bad_draft', 'Сохранённый текст повреждён.');
  let continuation: SendIntent | null = null;
  if (row['continuation'] != null) {
    const saved = record(row['continuation']);
    if (typeof saved['text'] !== 'string' || !['queued', 'interrupt'].includes(String(saved['mode']))) throw new UiSdkError('bad_draft', 'Сохранённая отправка повреждена.');
    continuation = {text: saved['text'], mode: saved['mode'] as SendIntent['mode'], target_turn_id: saved['target_turn_id'] === null ? null : atom(saved['target_turn_id']), model_ref: modelRef(saved['model_ref']), send_operation_key: atom(saved['send_operation_key']), provision: command(saved['provision']), resume: command(saved['resume']), resume_checked: saved['resume_checked'] === true};
  }
  const selected = row['model_operation'] == null ? null : record(row['model_operation']);
  const model_operation = selected ? {operation_key: atom(selected['operation_key']), resource_revision: atom(selected['resource_revision']), conversation_id: selected['conversation_id'] === null ? null : atom(selected['conversation_id']), model_ref: modelRef(selected['model_ref']), ...progress(selected)} : null;
  if (row['inherited_model_pending_admission'] != null && typeof row['inherited_model_pending_admission'] !== 'boolean') throw new UiSdkError('bad_draft', 'Сохранённый выбор модели повреждён.');
  return {text: row['text'], model_ref: row['model_ref'] == null ? null : modelRef(row['model_ref']), canonical_ref: row['canonical_ref'] == null ? null : conversationRef(row['canonical_ref']), continuation, model_operation, inherited_model_pending_admission: row['inherited_model_pending_admission'] === true};
}
export function jsonDraft(value: ComposerDraft): JsonObject {return JSON.parse(JSON.stringify(value)) as JsonObject;}
export function operationKey(prefix: string): string {return `${prefix}-${crypto.randomUUID()}`;}

export async function continueSend(options: {
  ctx: UiPluginContext;
  client: AssistantTextClient;
  draft: ComposerDraft;
  projectId: string | null;
  persist(): Promise<void>;
}): Promise<ConversationRef> {
  const {ctx, client, draft, persist} = options;
  const intent = draft.continuation;
  if (!intent) throw new UiSdkError('bad_draft', 'Нет сохранённого сообщения для отправки.');
  const workspace = bindingOf(ctx, 'workspace');
  const assistant = bindingOf(ctx, 'assistant');
  if (!draft.canonical_ref) {
    if (!intent.provision) {
      const home = record(await ctx.query(workspace, 'home', {}));
      intent.provision = {operation_key: operationKey('provision'), revision: atom(home['resource_revision']), action: {kind: 'conversation_create', title: 'Новый чат', project_id: options.projectId, task_id: null}};
      await persist();
    }
    const status = await ctx.command(workspace, 'apply', {action: intent.provision.action}, intent.provision.revision, {operationKey: intent.provision.operation_key});
    trackCommand(intent.provision, status); await persist();
    const result = managedResult(status);
    const ref = conversationRef(result['conversation_ref']);
    if (ref.provider_instance_id !== assistant.instance_id) throw new UiSdkError('scope_mismatch', 'Новый чат относится к другому подключению.');
    draft.canonical_ref = ref;
    draft.model_ref = {...intent.model_ref}; draft.inherited_model_pending_admission = true;
    await persist();
  }
  const ref = draft.canonical_ref;
  if (ref.provider_instance_id !== assistant.instance_id) throw new UiSdkError('scope_mismatch', 'Этот чат относится к другому подключению.');
  if (!intent.resume_checked) {
    const actions = record(await ctx.query(workspace, 'actions', {kind: 'conversation', item_id: ref.conversation_id}));
    if (actions['item_id'] !== ref.conversation_id || actions['kind'] !== 'conversation' || typeof actions['archived'] !== 'boolean') throw new UiSdkError('bad_response', 'Размещение чата не подтверждено.');
    if (actions['archived']) {
      if (record(actions['restore'])['allowed'] !== true) throw new UiSdkError('command_rejected', 'Этот чат пока нельзя вернуть из архива.');
      intent.resume = {operation_key: operationKey('resume'), revision: atom(actions['resource_revision']), action: {kind: 'conversation_update', conversation_id: ref.conversation_id, title: atom(actions['title']), archived: false}};
    }
    intent.resume_checked = true;
    await persist();
  }
  if (intent.resume) {
    const status = await ctx.command(workspace, 'apply', {action: intent.resume.action}, intent.resume.revision, {operationKey: intent.resume.operation_key});
    trackCommand(intent.resume, status); await persist(); managedResult(status);
  }
  let snapshot = await client.snapshot();
  const issued = () => snapshot.connected ? snapshot.hello : snapshot.remembered_directory;
  if (snapshot.conversation_provider_instance_id !== ref.provider_instance_id || !issued()?.conversations.some(row => row.conversation_id === ref.conversation_id)) {
    if (!client.refreshDirectory) throw new UiSdkError('client_update_required', 'Для нового чата обновите приложение.');
    snapshot = await client.refreshDirectory();
  }
  if (snapshot.conversation_provider_instance_id !== ref.provider_instance_id || !issued()?.conversations.some(row => row.conversation_id === ref.conversation_id)) throw new UiSdkError('command_pending', 'Чат создан. Проверяю подключение перед отправкой.');
  await client.submit(ref.conversation_id, intent.text, intent.mode, intent.target_turn_id, {operationKey: intent.send_operation_key, modelRef: intent.model_ref});
  draft.text = draft.text === intent.text ? '' : draft.text;
  draft.model_ref = intent.model_ref;
  draft.continuation = null;
  await persist();
  return ref;
}

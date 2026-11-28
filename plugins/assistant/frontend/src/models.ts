import {UiSdkError, type JsonObject, type UiBackendBinding, type UiCommandStatus, type UiPluginContext} from '@serafima/ui-sdk';

export interface ModelRef {readonly model_id: string; readonly catalog_revision: string}
export interface ModelOption {readonly model_id: string; readonly label: string; readonly available: boolean; readonly unavailable_reason: string | null}
export interface ModelState {
  readonly provider_instance_id: string;
  readonly resource_revision: string;
  readonly catalog_revision: string;
  readonly models: readonly ModelOption[];
  readonly default_model_id: string | null;
  readonly conversation_model_id: string | null;
  readonly last_model_id: string | null;
}

function object(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new UiSdkError('bad_response', 'Модели пока недоступны. Обновите подключение.');
  return value as Record<string, unknown>;
}
function text(value: unknown): string {
  if (typeof value !== 'string' || !value.trim() || value.length > 2048) throw new UiSdkError('bad_response', 'Сервер вернул неверное описание модели.');
  return value;
}
function nullable(value: unknown): string | null {return value === null ? null : text(value);}
export function modelRef(value: unknown): ModelRef {
  const row = object(value);
  if (Object.keys(row).length !== 2) throw new UiSdkError('bad_response', 'Выбор модели повреждён.');
  return {model_id: text(row['model_id']), catalog_revision: text(row['catalog_revision'])};
}
export function modelState(value: unknown, expectedProvider: string): ModelState {
  const row = object(value);
  const keys = ['provider_instance_id', 'resource_revision', 'catalog_revision', 'models', 'default_model_id', 'conversation_model_id', 'last_model_id'];
  if (Object.keys(row).length !== keys.length || keys.some(key => !Object.hasOwn(row, key)) || row['provider_instance_id'] !== expectedProvider || !Array.isArray(row['models']) || row['models'].length > 128) throw new UiSdkError('bad_response', 'Каталог моделей не подтверждён.');
  const models = row['models'].map(value => {
    const entry = object(value);
    if (Object.keys(entry).length !== 4 || typeof entry['available'] !== 'boolean') throw new UiSdkError('bad_response', 'Описание модели повреждено.');
    return {model_id: text(entry['model_id']), label: text(entry['label']), available: entry['available'], unavailable_reason: nullable(entry['unavailable_reason'])};
  });
  if (new Set(models.map(model => model.model_id)).size !== models.length) throw new UiSdkError('bad_response', 'Каталог содержит повтор модели.');
  return {provider_instance_id: expectedProvider, resource_revision: text(row['resource_revision']), catalog_revision: text(row['catalog_revision']), models, default_model_id: nullable(row['default_model_id']), conversation_model_id: nullable(row['conversation_model_id']), last_model_id: nullable(row['last_model_id'])};
}
export function bindingOf(ctx: UiPluginContext, alias: string): UiBackendBinding {
  const state = ctx.state as {bindings?: Readonly<Record<string, UiBackendBinding>>} | null;
  const binding = state?.bindings?.[alias];
  if (!binding || binding.endpoint !== 'primary' || !binding.instance_id) throw new UiSdkError('backend_unavailable', 'Обновите состав приложения для этого действия.');
  return binding;
}
export function managedResult(status: UiCommandStatus): JsonObject {
  if (status.status === 'known' && status.receipt?.result) return status.receipt.result;
  if (status.status === 'blocked') throw new UiSdkError('command_rejected', 'Действие не выполнено. Обновите состояние перед новой попыткой.');
  throw new UiSdkError('command_pending', 'Проверяю прежнее действие. Нового запуска не будет.');
}
export function effectiveModel(state: ModelState, draft = false): ModelRef | null {
  const id = state.conversation_model_id ?? (draft ? state.last_model_id : null) ?? state.default_model_id;
  return id === null ? null : {model_id: id, catalog_revision: state.catalog_revision};
}

export async function readModels(ctx: UiPluginContext, conversationId: string | null): Promise<ModelState> {
  const binding = bindingOf(ctx, 'assistant');
  return modelState(await ctx.query(binding, 'models', {conversation_id: conversationId}), binding.instance_id);
}

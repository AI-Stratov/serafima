<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from 'vue';
import {useUiContext, UiSdkError, type JsonObject} from '@serafima/ui-sdk';
import {nativeTextClient, type AssistantDrafts, type AssistantTextClient, type TextEntry, type TextEvent, type TextOutboxCommand, type TextSnapshot} from './text';
import {activeTurnOf, draftScopeKey, mergeTurns, outboxActions, shouldSend, type PanelMessage} from './panel';
import MarkdownReply from './MarkdownReply.vue';
import {conversationContext, conversationViewContext, draftContext, scopedConversationAvailable} from './scope';
import {readScopedDraft} from './drafts';
import {CONVERSATION_PROMOTED_EVENT, DRAFT_STATUS_EVENT, type ConversationPromotion} from '@serafima/conversation-ui-contracts';
import {bindingOf, effectiveModel, managedResult, modelState, readModels, type ModelState} from './models';
import {composerDraft, continueSend, jsonDraft, operationKey, trackCommand, type ComposerDraft} from './continuation';

const props = defineProps<{client?: AssistantTextClient; drafts?: AssistantDrafts; context?: unknown}>();
const ctx = useUiContext();
const draftScoped = ctx.mount.context_contract === 'assistant.draft.v1';
const viewScoped = ctx.mount.context_contract === 'assistant.conversation.view.v1';
const scoped = ctx.mount.context_contract === 'assistant.conversation.v1' || draftScoped || viewScoped;
const modern = (ctx.state as {config?: {chat_models?: unknown}} | null)?.config?.chat_models === true;
const localDraft = computed(() => draftScoped ? draftContext(props.context) : null);
const composer = ref<ComposerDraft>(composerDraft(null));
const viewContext = computed(() => viewScoped ? conversationViewContext(props.context) : null);
const scopedContext = computed(() => draftScoped ? composer.value.canonical_ref ? {conversation_ref: composer.value.canonical_ref} : null : viewScoped ? viewContext.value : scoped ? conversationContext(props.context) : null);
const models = ref<ModelState | null>(null);
const modelBusy = ref(false);
const retryBusy = ref(false);
const modelError = ref('');
const panelElement = ref<HTMLElement | null>(null);
const directoryProvider = ref<string | null>(null);
const configuredProvider = computed(() => {try {return bindingOf(ctx, 'assistant').instance_id;} catch {return null;}});
const scopeAvailable = ref(false);
const scopeError = ref('');
let scopeInitialized = false;
const Button = ctx.design.components.Button;
const client = props.client ?? nativeTextClient();
const drafts = props.drafts ?? (ctx.drafts as unknown as AssistantDrafts);
const connected = ref(false);
const directory = ref<TextSnapshot['hello']>(null);
const conversationId = ref('');
const conversationAvailable = computed(() => draftScoped && !composer.value.canonical_ref ? connected.value && configuredProvider.value !== null && directoryProvider.value === configuredProvider.value : (!scoped || (scopeAvailable.value && directoryProvider.value === scopedContext.value?.conversation_ref.provider_instance_id && conversationId.value === scopedContext.value.conversation_ref.conversation_id)) && (directory.value?.conversations.some(value => value.conversation_id === conversationId.value) ?? false));
const history = ref<TextEntry[]>([]);
const nextBefore = ref<number | null>(null);
const messages = ref<PanelMessage[]>([]);
const outbox = ref<readonly TextOutboxCommand[]>([]);
const draftText = ref('');
const mode = ref<'queued' | 'interrupt'>('queued');
const bad = ref('');
const draftError = ref('');
const draftReady = ref(false);
const composing = ref(false);
const busy = ref(false);
const loading = ref(true);
const loadingOlder = ref(false);
const pendingActions = ref(new Set<string>());
const feed = ref<HTMLElement | null>(null);
const input = ref<HTMLTextAreaElement | null>(null);
const activeTurn = computed(() => activeTurnOf(history.value));
const modelValue = computed(() => composer.value.model_ref?.catalog_revision === models.value?.catalog_revision ? composer.value.model_ref?.model_id ?? '' : '');
const modelAllowed = computed(() => !modern || composer.value.continuation !== null || models.value?.models.some(option => option.model_id === modelValue.value && option.available) === true);
const retryableOperation = computed(() => {
  const model = composer.value.model_operation;
  if (model?.operation_id && model.operation_status === 'unknown') return {kind: 'model' as const, operation: model};
  const operation = [composer.value.continuation?.provision, composer.value.continuation?.resume].find(value => value?.operation_id && value.operation_status === 'unknown');
  return operation ? {kind: 'send' as const, operation} : null;
});
const savedMessages = computed(() => outbox.value.filter(command => command.state === 'pending' && command.mutation['op'] === 'submit').length);
let cursor: number | null = null;
let unsubscribe: (() => void) | null = null;
let refreshing = false;
let scheduled = false;
let snapshotVersion = 0;
let disposed = false;
let followTail = true;
let selection = 0;
let trackedCursor = 0;
let olderRequest = 0;
let draftWrites = Promise.resolve();
let catchupTimer: ReturnType<typeof setTimeout> | null = null;

function visible(): boolean {
  return document.visibilityState === 'visible';
}
function sameComposer(value: ComposerDraft, context: string): boolean {return !disposed && composer.value === value && JSON.stringify(props.context) === context;}
function requireComposer(value: ComposerDraft, context: string): void {if (!sameComposer(value, context)) throw new UiSdkError('draft_context_changed', 'Прежнее действие сохранено в своём чате.');}

function scheduleCatchup(): void {
  if (catchupTimer !== null) clearTimeout(catchupTimer);
  catchupTimer = null;
  if (disposed || !connected.value || !conversationAvailable.value || !visible()) return;
  catchupTimer = setTimeout(() => {
    catchupTimer = null;
    void refreshVisible().finally(scheduleCatchup);
  }, 2000);
}

function onForeground(): void {
  if (!visible()) {
    scheduleCatchup();
    return;
  }
  void refreshVisible().finally(scheduleCatchup);
}

watch([connected, conversationId, conversationAvailable], scheduleCatchup);

function draftKey(id: string): JsonObject {
  return {
    owner: ctx.owner as unknown as JsonObject,
    surface: ctx.mount.surface_ref as unknown as JsonObject,
    context_contract: viewScoped ? 'assistant.conversation.v1' : ctx.mount.context_contract,
    scope_key: draftScoped ? `assistant-draft:${localDraft.value!.draft_id}` : draftScopeKey(id),
  };
}

async function saveDraft(): Promise<boolean> {
  const id = conversationId.value;
  const text = draftText.value;
  if ((!id && !draftScoped) || !draftReady.value) return true;
  composer.value.text = text;
  const value = modern ? jsonDraft(composer.value) : {text};
  const key = draftKey(id);
  if (draftScoped && localDraft.value) panelElement.value?.dispatchEvent(new CustomEvent(DRAFT_STATUS_EVENT, {bubbles: true, detail: {draft_id: localDraft.value.draft_id, nonempty: text.trim().length > 0}}));
  const canonical = draftScoped && composer.value.canonical_ref ? {...key, context_contract: 'assistant.conversation.v1', scope_key: draftScopeKey(composer.value.canonical_ref.conversation_id)} : null;
  draftWrites = draftWrites.catch(() => undefined).then(async () => {
    if (canonical) await drafts.save(canonical, value);
    await drafts.save(key, value);
  });
  try {
    await draftWrites;
    if (id === conversationId.value) draftError.value = '';
    return true;
  } catch (error) {
    if (id === conversationId.value) draftError.value = error instanceof UiSdkError && error.code === 'draft_publication_unknown'
      ? 'Сохранение не подтверждено. Скопируйте набранный текст перед перезапуском приложения.'
      : 'Не удалось сохранить набранный текст.';
    return false;
  }
}

function verifiedDraftScope(id: string): boolean {
  return !disposed && scopeInitialized && scopeAvailable.value && directoryProvider.value === scopedContext.value?.conversation_ref.provider_instance_id && id === conversationId.value && id === scopedContext.value?.conversation_ref.conversation_id && conversationAvailable.value;
}

async function loadDraft(id: string): Promise<boolean> {
  draftReady.value = false;
  draftText.value = '';
  try {
    await draftWrites.catch(() => undefined);
    let value = (scoped && !draftScoped ? await readScopedDraft(drafts, draftKey(id), id, directory.value?.default_conversation_id ?? null, () => verifiedDraftScope(id)) : await drafts.read(draftKey(id))) as {text?: unknown} | null;
    if (id !== conversationId.value || (scoped && !draftScoped && !verifiedDraftScope(id))) return false;
    if (modern) {
      const restored = composerDraft(value);
      if (draftScoped && restored.canonical_ref) {
        const canonical = {...draftKey(id), context_contract: 'assistant.conversation.v1', scope_key: draftScopeKey(restored.canonical_ref.conversation_id)};
        const saved = await drafts.read(canonical);
        if (saved !== null) value = saved as {text?: unknown};
      }
      composer.value = composerDraft(value);
      if (!draftScoped && scopedContext.value) {
        const ref = scopedContext.value.conversation_ref;
        if (composer.value.canonical_ref && (composer.value.canonical_ref.provider_instance_id !== ref.provider_instance_id || composer.value.canonical_ref.conversation_id !== ref.conversation_id)) throw new UiSdkError('scope_mismatch', 'Сохранённый текст относится к другому чату.');
        composer.value.canonical_ref = ref;
      }
      if (draftScoped && composer.value.canonical_ref) conversationId.value = composer.value.canonical_ref.conversation_id;
    }
    draftText.value = typeof value?.text === 'string' ? value.text : '';
    draftReady.value = true;
    draftError.value = '';
    return true;
  } catch (error) {
    if (id === conversationId.value) draftError.value = error instanceof UiSdkError && error.code === 'draft_recovery_required'
      ? 'Сохранённый текст требует явного выбора. Закройте приложение и выполните восстановление черновиков.'
      : 'Не удалось загрузить набранный текст.';
    return false;
  }
}

function rebuild(scroll = true): void {
  messages.value = mergeTurns(history.value, [...outbox.value], conversationId.value);
  if (scroll && followTail) {
    void nextTick(() => {
      if (feed.value) feed.value.scrollTop = feed.value.scrollHeight;
    });
  }
}

function onScroll(): void {
  if (feed.value) {
    followTail = feed.value.scrollHeight - feed.value.clientHeight - feed.value.scrollTop < 32;
  }
}

async function refreshModels(): Promise<void> {
  if (!modern || !connected.value) return;
  const current = composer.value; const context = JSON.stringify(props.context);
  const provider = bindingOf(ctx, 'assistant').instance_id;
  if (directoryProvider.value !== provider || scopedContext.value && scopedContext.value.conversation_ref.provider_instance_id !== provider) throw new UiSdkError('scope_mismatch', 'Модели относятся к другому подключению. Обновите рабочее место.');
  const state = await readModels(ctx, composer.value.canonical_ref?.conversation_id ?? (conversationId.value || null));
  if (!sameComposer(current, context)) return;
  models.value = state;
  if (composer.value.inherited_model_pending_admission && state.conversation_model_id !== null) {
    composer.value.inherited_model_pending_admission = false;
    if (!composer.value.continuation && !composer.value.model_operation) composer.value.model_ref = effectiveModel(state);
  }
  if (!composer.value.continuation && !composer.value.model_operation) {
    if (!composer.value.inherited_model_pending_admission) {
      if (!draftScoped || composer.value.model_ref === null) composer.value.model_ref = effectiveModel(state, draftScoped && composer.value.canonical_ref === null);
      else if (state.models.some(option => option.model_id === composer.value.model_ref!.model_id)) composer.value.model_ref = {...composer.value.model_ref, catalog_revision: state.catalog_revision};
    }
    await saveDraft();
  }
  modelError.value = '';
}

async function chooseModel(id: string): Promise<void> {
  if (!modern || !models.value || modelBusy.value || retryBusy.value || composer.value.continuation) return;
  const selected = models.value.models.find(option => option.model_id === id && option.available);
  if (!selected && !composer.value.model_operation) return;
  modelBusy.value = true;
  const current = composer.value; const context = JSON.stringify(props.context);
  try {
    const provider = bindingOf(ctx, 'assistant').instance_id;
    if (directoryProvider.value !== provider || scopedContext.value && scopedContext.value.conversation_ref.provider_instance_id !== provider) throw new UiSdkError('scope_mismatch', 'Этот выбор относится к другому подключению.');
    if (!composer.value.model_operation) {
      composer.value.model_operation = {operation_key: operationKey('model'), resource_revision: models.value.resource_revision, conversation_id: composer.value.canonical_ref?.conversation_id ?? (conversationId.value || null), model_ref: {model_id: id, catalog_revision: models.value.catalog_revision}};
      if (!await saveDraft()) throw new UiSdkError('draft_save_failed', 'Не удалось сохранить выбор перед отправкой.');
    }
    requireComposer(current, context);
    const saved = composer.value.model_operation;
    const status = await ctx.command(bindingOf(ctx, 'assistant'), 'model_select', {conversation_id: saved.conversation_id, model_ref: {...saved.model_ref}}, saved.resource_revision, {operationKey: saved.operation_key});
    if (!sameComposer(current, context)) return;
    trackCommand(saved, status);
    if (!await saveDraft()) throw new UiSdkError('draft_save_failed', 'Подтверждение выбора не удалось сохранить.');
    models.value = modelState(managedResult(status), provider);
    composer.value.model_ref = saved.model_ref;
    composer.value.inherited_model_pending_admission = false;
    composer.value.model_operation = null;
    if (!await saveDraft()) throw new UiSdkError('draft_save_failed', 'Выбор принят, но его сохранение не подтверждено.');
    modelError.value = '';
  } catch (error) {modelError.value = error instanceof UiSdkError ? error.message : 'Не удалось подтвердить выбор модели.';}
  finally {modelBusy.value = false;}
}
async function retryPrevious(): Promise<void> {
  const target = retryableOperation.value;
  if (!target?.operation.operation_id || retryBusy.value || busy.value || modelBusy.value) return;
  retryBusy.value = true;
  const current = composer.value; const context = JSON.stringify(props.context);
  let resume = false;
  try {
    const status = await ctx.retryCommand(target.operation.operation_id);
    if (!sameComposer(current, context)) return;
    trackCommand(target.operation, status);
    if (!await saveDraft()) throw new UiSdkError('draft_save_failed', 'Подтверждение прежнего действия не удалось сохранить.');
    const result = managedResult(status);
    if (target.kind === 'model') {
      const selected = composer.value.model_operation;
      if (!selected || selected !== target.operation) throw new UiSdkError('scope_mismatch', 'Выбор модели уже изменился.');
      models.value = modelState(result, bindingOf(ctx, 'assistant').instance_id);
      composer.value.model_ref = selected.model_ref; composer.value.model_operation = null;
      composer.value.inherited_model_pending_admission = false;
      if (!await saveDraft()) throw new UiSdkError('draft_save_failed', 'Выбор принят, но его сохранение не подтверждено.');
      modelError.value = '';
    } else resume = true;
  } catch (error) {
    const message = error instanceof UiSdkError ? error.message : 'Не удалось подтвердить прежнее действие.';
    if (target.kind === 'model') modelError.value = message; else bad.value = message;
  } finally {retryBusy.value = false;}
  if (resume) await send();
}

function announcePromotion(): void {
  if (!draftScoped || !localDraft.value || !composer.value.canonical_ref || composer.value.continuation || !panelElement.value) return;
  const key = draftKey(conversationId.value);
  const detail: ConversationPromotion = {
    draft_id: localDraft.value.draft_id,
    project_id: localDraft.value.project_id,
    conversation_ref: {...composer.value.canonical_ref},
    acknowledge: async () => {await draftWrites; await ctx.drafts.delete(key as never);},
  };
  panelElement.value.dispatchEvent(new CustomEvent(CONVERSATION_PROMOTED_EVENT, {bubbles: true, detail}));
}

async function refresh(): Promise<void> {
  const version = ++snapshotVersion;
  let snapshot = await client.snapshot();
  if (scoped && !scopeInitialized && scopedContext.value && !scopedConversationAvailable(scopedContext.value, snapshot) && snapshot.connected && snapshot.directory_refresh_supported === true && client.refreshDirectory) {
    try {snapshot = await client.refreshDirectory();}
    catch {snapshot = await client.snapshot();}
  }
  if (version !== snapshotVersion || disposed) return;
  cursor = Math.max(cursor ?? 0, snapshot.cursor);
  const liveHello = snapshot.connected ? snapshot.hello : null;
  connected.value = liveHello !== null;
  directory.value = liveHello ?? snapshot.remembered_directory ?? null;
  outbox.value = snapshot.commands;
  directoryProvider.value = snapshot.conversation_provider_instance_id ?? null;
  if (modern && draftScoped && !draftReady.value) await loadDraft(conversationId.value);
  if (version !== snapshotVersion || disposed) return;
  scopeAvailable.value = scopedContext.value !== null && scopedConversationAvailable(scopedContext.value, snapshot);
  if (draftScoped && !composer.value.canonical_ref) {
    scopeAvailable.value = configuredProvider.value !== null && directoryProvider.value === configuredProvider.value;
    scopeInitialized = true;
    scopeError.value = directoryProvider.value && !scopeAvailable.value ? 'Этот черновик относится к другому подключению.' : '';
  } else if (scoped) {
    scopeInitialized = scopeAvailable.value;
    scopeError.value = scopeAvailable.value ? '' : directoryProvider.value && directoryProvider.value !== scopedContext.value?.conversation_ref.provider_instance_id ? 'Этот разговор относится к другому подключению. Обновите рабочее место.' : snapshot.connected && snapshot.directory_refresh_supported !== true ? 'Для этого разговора обновите приложение.' : 'Этот разговор пока недоступен. Обновите рабочее место.';
  }
  let draftLoad: Promise<boolean> | null = null;
  if (scoped && scopedContext.value && scopeAvailable.value) {
    const desired = scopedContext.value.conversation_ref.conversation_id;
    if (!conversationId.value) conversationId.value = desired;
    if (conversationId.value === desired && !draftReady.value && conversationAvailable.value) draftLoad = loadDraft(desired);
  } else if (!scoped && directory.value && !conversationId.value) {
    const {conversations, default_conversation_id} = directory.value;
    conversationId.value = conversations.find(value => value.conversation_id === default_conversation_id)?.conversation_id ?? conversations[0]?.conversation_id ?? '';
    if (conversationId.value) draftLoad = loadDraft(conversationId.value);
  }
  rebuild();
  if (draftLoad) await draftLoad;
  if (modern) {
    try {await refreshModels();} catch (error) {modelError.value = error instanceof UiSdkError ? error.message : 'Не удалось прочитать модели.';}
    if (draftScoped && !composer.value.continuation && composer.value.canonical_ref) void nextTick(announcePromotion);
  }
  if (version !== snapshotVersion || disposed || !connected.value || !visible()) return;
  void refreshHistory().catch(() => {
    if (connected.value && conversationAvailable.value && !disposed) bad.value = 'Не удалось обновить разговор. Попробуйте ещё раз.';
  });
}

async function refreshHistory(): Promise<void> {
  if (refreshing) {
    scheduled = true;
    return;
  }
  refreshing = true;
  try {
    do {
      scheduled = false;
      const id = conversationId.value;
      if (!id || !conversationAvailable.value || !connected.value || disposed || !visible()) return;
      try {
        const page = await client.history(id, null, 10);
        if (disposed || !connected.value || !conversationAvailable.value) return;
        if (id !== conversationId.value) {
          scheduled = true;
          continue;
        }
        const turns = new Map(history.value.map(entry => [entry.turn_id, entry]));
        for (const entry of page.entries) turns.set(entry.turn_id, entry);
        if (history.value.length === 0) nextBefore.value = page.next_before_seq;
        history.value = [...turns.values()].sort((a, b) => a.accepted_seq - b.accepted_seq);
        rebuild();
        const recent = new Set(page.entries.map(entry => entry.turn_id));
        const tracked = history.value.filter(entry => !recent.has(entry.turn_id) && (
          entry.state === 'queued' || entry.state === 'running' ||
          entry.reply?.handoff === 'pending' || entry.reply?.handoff === 'offering'
        ));
        const start = trackedCursor % Math.max(tracked.length, 1);
        const pending = [...tracked.slice(start), ...tracked.slice(0, start)].slice(0, 10);
        trackedCursor = start + pending.length;
        for (const entry of pending) {
          if (id !== conversationId.value || disposed || !connected.value || !conversationAvailable.value || !visible()) break;
          const updated = await client.get(id, entry.turn_id);
          if (id !== conversationId.value || disposed || !connected.value || !conversationAvailable.value) break;
          history.value = history.value.map(value => value.turn_id === updated.turn_id ? updated : value);
          rebuild();
        }
      } catch (error) {
        if (id === conversationId.value) throw error;
        scheduled = true;
      }
    } while (scheduled && connected.value && conversationAvailable.value && !disposed);
  } finally {
    refreshing = false;
  }
}

async function refreshVisible(): Promise<void> {
  try {
    await refresh();
  } catch {
    bad.value = 'Не удалось обновить разговор. Попробуйте ещё раз.';
  }
}

function onTextEvent(event: TextEvent): void {
  if (cursor === null) return;
  const seq = typeof event.seq === 'number' ? event.seq : 0;
  if (event.gap !== undefined || seq > cursor + 1) {
    void refreshVisible();
    return;
  }
  if (seq <= cursor) return;
  cursor = seq;
  if (event.kind !== 'sent') void refreshVisible();
}

async function loadOlder(): Promise<void> {
  if (!connected.value || !conversationAvailable.value || nextBefore.value === null || loadingOlder.value) return;
  loadingOlder.value = true;
  const request = ++olderRequest;
  const id = conversationId.value;
  try {
    const page = await client.history(id, nextBefore.value, 10);
    if (request !== olderRequest || disposed || id !== conversationId.value || !connected.value || !conversationAvailable.value) return;
    const height = feed.value?.scrollHeight ?? 0;
    const top = feed.value?.scrollTop ?? 0;
    const known = new Set(history.value.map(entry => entry.turn_id));
    history.value = [...page.entries.filter(entry => !known.has(entry.turn_id)), ...history.value];
    nextBefore.value = page.next_before_seq;
    rebuild(false);
    await nextTick();
    if (request === olderRequest && feed.value) feed.value.scrollTop = top + feed.value.scrollHeight - height;
  } catch {
    if (request === olderRequest && !disposed) bad.value = 'Не удалось загрузить предыдущие сообщения.';
  } finally {
    if (request === olderRequest) loadingOlder.value = false;
  }
}

async function selectConversation(id: string, scopeSelection = false): Promise<void> {
  if ((!scopeSelection && (loading.value || id === conversationId.value)) || (!scopeSelection && !directory.value?.conversations.some(value => value.conversation_id === id))) return;
  const current = ++selection;
  loading.value = true;
  if (!await saveDraft()) {
    loading.value = false;
    return;
  }
  if (current !== selection) return;
  olderRequest += 1;
  loadingOlder.value = false;
  conversationId.value = id;
  trackedCursor = 0;
  history.value = [];
  nextBefore.value = null;
  messages.value = [];
  bad.value = '';
  mode.value = 'queued';
  followTail = true;
  if (scopeSelection) {scopeInitialized = false; draftReady.value = false;}
  else await loadDraft(id);
  await refreshVisible();
  if (current === selection) loading.value = false;
}

async function send(): Promise<void> {
  const text = draftText.value;
  const id = conversationId.value;
  if ((!text.trim() && !composer.value.continuation) || busy.value || retryBusy.value || loading.value || !draftReady.value || !conversationAvailable.value || modelBusy.value || composer.value.model_operation || !modelAllowed.value) return;
  const target = activeTurn.value?.turn_id ?? null;
  if (mode.value === 'interrupt' && target === null && !composer.value.continuation) {
    bad.value = 'Сейчас нет ответа, который можно прервать.';
    return;
  }
  busy.value = true;
  const current = composer.value; const context = JSON.stringify(props.context);
  bad.value = '';
  try {
    if (modern) {
      const provider = bindingOf(ctx, 'assistant').instance_id;
      if (directoryProvider.value !== provider || scopedContext.value && scopedContext.value.conversation_ref.provider_instance_id !== provider || (!composer.value.continuation && models.value?.provider_instance_id !== provider) || models.value && models.value.provider_instance_id !== provider) throw new UiSdkError('scope_mismatch', 'Этот чат или модель относятся к другому подключению.');
      if (!composer.value.continuation) {
        if (!composer.value.model_ref) throw new UiSdkError('model_unavailable', 'Выберите доступную модель.');
        composer.value.text = text;
        if (scopedContext.value) composer.value.canonical_ref = scopedContext.value.conversation_ref;
        composer.value.continuation = {text, mode: mode.value, target_turn_id: mode.value === 'interrupt' ? target : null, model_ref: {...composer.value.model_ref}, send_operation_key: operationKey('send'), provision: null, resume: null, resume_checked: viewContext.value?.archived !== true};
        if (!await saveDraft()) throw new UiSdkError('draft_save_failed', 'Сначала подтвердите сохранение текста.');
      }
      requireComposer(current, context);
      const ref = await continueSend({ctx, client, draft: composer.value, projectId: localDraft.value?.project_id ?? null, persist: async () => {
        requireComposer(current, context);
        draftText.value = composer.value.text;
        if (!await saveDraft()) throw new UiSdkError('draft_save_failed', 'Сохранение отправки не подтверждено. Набранный текст остался здесь.');
      }});
      requireComposer(current, context);
      conversationId.value = ref.conversation_id;
      draftText.value = composer.value.text;
      mode.value = 'queued';
      await refreshVisible();
      await nextTick();
      announcePromotion();
      return;
    }
    await client.submit(id, text, mode.value, mode.value === 'interrupt' ? target : null);
    if (id === conversationId.value) {
      if (draftText.value === text) draftText.value = '';
      mode.value = 'queued';
      followTail = true;
      await saveDraft();
    }
    await refreshVisible();
    if (id === conversationId.value) input.value?.focus();
  } catch (error) {
    if (modern && error instanceof UiSdkError && error.code === 'input_discarded') {
      composer.value.continuation = null;
      await saveDraft();
      bad.value = 'Предыдущая отправка убрана. Текст остался здесь; отправьте его заново.';
    } else bad.value = error instanceof UiSdkError ? error.message : 'Не удалось отправить сообщение. Набранный текст остался в поле.';
  } finally {
    busy.value = false;
  }
}

function onEnter(event: KeyboardEvent): void {
  if (shouldSend(event.shiftKey, composing.value || event.isComposing)) {
    event.preventDefault();
    void send();
  }
}

async function cancelTurn(turnId: string): Promise<void> {
  if (pendingActions.value.has(turnId)) return;
  pendingActions.value.add(turnId);
  bad.value = '';
  try {
    await client.cancel(conversationId.value, turnId);
    await refreshVisible();
  } catch {
    bad.value = 'Не удалось отменить ответ. Попробуйте ещё раз.';
  } finally {
    pendingActions.value.delete(turnId);
  }
}

async function rowAction(localId: string, action: 'retry' | 'discard'): Promise<void> {
  if (pendingActions.value.has(localId)) return;
  pendingActions.value.add(localId);
  bad.value = '';
  try {
    if (action === 'retry') await client.retry(localId);
    else await client.discard(localId);
    await refreshVisible();
  } catch {
    bad.value = action === 'retry' ? 'Не удалось отправить сообщение ещё раз.' : 'Не удалось убрать сообщение.';
  } finally {
    pendingActions.value.delete(localId);
  }
}

function actionsFor(message: PanelMessage): readonly ('retry' | 'discard')[] {
  return message.localId !== null ? outboxActions(message.state as TextOutboxCommand['state']) : [];
}

function canCancel(message: PanelMessage): boolean {
  return message.mine && message.localId === null && !message.cancelRequested && (message.state === 'running' || message.state === 'queued');
}

function statusOf(message: PanelMessage): string {
  if (message.cancelRequested && (message.state === 'running' || message.state === 'queued')) return 'Отмена запрошена';
  switch (message.state) {
    case 'pending': return connected.value ? 'Отправляется…' : 'Отправлю после подключения';
    case 'confirmed': return 'Сообщение принято';
    case 'blocked': return 'Сообщение не отправлено';
    case 'queued': return 'Ожидает ответа';
    case 'running': return message.mine ? 'Готовлю ответ…' : 'Готовлю сообщение…';
    case 'cancelled': return 'Отменено';
    case 'interrupted': return 'Ответ прерван';
    case 'failed': return message.error ? '' : 'Не удалось подготовить ответ';
    default: return '';
  }
}

async function reload(): Promise<void> {
  if (loading.value) return;
  loading.value = true;
  try {
    const snapshot = await client.snapshot();
    if (!snapshot.connected && snapshot.directory_refresh_supported === true && client.refreshDirectory) {
      await client.refreshDirectory();
      await refresh();
    }
    if (conversationId.value || draftScoped) {
      const ready = draftReady.value ? await saveDraft() : await loadDraft(conversationId.value);
      if (!ready) return;
    }
    bad.value = '';
    if (!draftScoped && scopedContext.value && scopedContext.value.conversation_ref.conversation_id !== conversationId.value) await selectConversation(scopedContext.value.conversation_ref.conversation_id, true);
    else await refreshVisible();
  } catch {
    bad.value = 'Не удалось обновить разговор. Попробуйте ещё раз.';
  } finally {
    loading.value = false;
  }
}

watch([() => scopedContext.value?.conversation_ref.provider_instance_id, () => scopedContext.value?.conversation_ref.conversation_id], () => {
  if (!draftScoped && scopedContext.value) void selectConversation(scopedContext.value.conversation_ref.conversation_id, true);
});

onMounted(() => {
  window.addEventListener('focus', onForeground);
  document.addEventListener('visibilitychange', onForeground);
  void (async () => {
    const stop = await client.subscribe(onTextEvent);
    if (disposed) {
      stop();
      return;
    }
    unsubscribe = stop;
    await refreshVisible();
  })().catch(() => {
    bad.value = 'Не удалось подключиться к разговору.';
  }).finally(() => {
    loading.value = false;
    scheduleCatchup();
  });
});

onBeforeUnmount(() => {
  disposed = true;
  window.removeEventListener('focus', onForeground);
  document.removeEventListener('visibilitychange', onForeground);
  scheduleCatchup();
  unsubscribe?.();
  unsubscribe = null;
});
</script>

<template>
  <section ref="panelElement" class="assistant-panel" :class="{'assistant-compact': modern}" data-testid="assistant-panel" aria-label="Разговор с Симой">
    <header v-if="!scoped" class="assistant-header">
      <h1>Серафима</h1>
      <span data-testid="assistant-connection" role="status">{{ loading ? 'Подключаюсь…' : connected ? 'На связи' : 'Нет связи' }}</span>
    </header>
    <p v-else-if="!connected" class="assistant-empty" role="status">Нет связи. Сообщения отправятся после подключения. <Button v-if="!draftError && !scopeError && !bad" data-testid="assistant-refresh" :disabled="loading" @activate="reload">Обновить</Button></p>
    <nav v-if="!scoped && ((directory?.conversations.length ?? 0) > 1 || (!conversationAvailable && (directory?.conversations.length ?? 0) > 0))" class="assistant-conversations" data-testid="assistant-conversations" aria-label="Разговоры">
      <Button v-for="conversation in directory?.conversations ?? []" :key="conversation.conversation_id" data-testid="assistant-conversation" :disabled="loading || conversation.conversation_id === conversationId" :aria-current="conversation.conversation_id === conversationId ? 'page' : undefined" @activate="selectConversation(conversation.conversation_id)">{{ conversation.title }}</Button>
    </nav>
    <div ref="feed" class="assistant-feed" data-testid="assistant-feed" @scroll="onScroll">
      <Button v-if="nextBefore !== null" class="assistant-older" data-testid="assistant-older" :disabled="loadingOlder || !connected || !conversationAvailable" @activate="loadOlder">{{ loadingOlder ? 'Загружаю…' : 'Предыдущие сообщения' }}</Button>
      <p v-if="!loading && conversationId && !conversationAvailable" class="assistant-empty" data-testid="assistant-conversation-unavailable" role="status">{{ scoped ? 'Этот разговор пока недоступен. Обновите рабочее место. Набранный текст остаётся здесь.' : 'Этот разговор больше недоступен. Набранный текст остаётся здесь. Выберите другой разговор.' }}</p>
      <p v-if="!loading && !directory && savedMessages" class="assistant-empty" data-testid="assistant-offline-queue" role="status">Сохранено сообщений: {{ savedMessages }}. Они отправятся после подключения.</p>
      <p v-else-if="messages.length === 0 && (!conversationId || conversationAvailable)" class="assistant-empty">{{ loading ? 'Загружаю разговор…' : !directory ? 'Разговор появится после подключения.' : !connected ? 'История появится после подключения.' : 'Напишите Симе' }}</p>
      <ol class="assistant-messages" data-testid="assistant-messages" role="log" aria-label="Сообщения" aria-live="polite" aria-relevant="additions text">
        <li v-for="message in messages" :key="message.turnId ?? message.localId ?? undefined" class="assistant-message" data-testid="assistant-message" :data-mine="message.mine">
          <div v-if="message.mine" class="assistant-own" data-testid="assistant-own" aria-label="Ваше сообщение">{{ message.text ?? '' }}</div>
          <MarkdownReply v-if="message.reply" :text="message.reply" />
          <div v-if="statusOf(message) || message.error || canCancel(message) || actionsFor(message).length" class="assistant-row-meta">
            <span v-if="statusOf(message)" data-testid="assistant-state">{{ statusOf(message) }}</span>
            <span v-if="message.error" data-testid="assistant-row-error" class="assistant-row-error" role="alert">{{ message.error }}</span>
            <Button v-if="canCancel(message)" :data-testid="message.state === 'running' ? 'assistant-stop' : 'assistant-cancel'" :disabled="pendingActions.has(message.turnId!)" @activate="cancelTurn(message.turnId!)">{{ message.state === 'running' ? 'Остановить' : 'Отменить' }}</Button>
            <Button v-for="action in actionsFor(message)" :key="action" :data-testid="`assistant-${action}`" :disabled="pendingActions.has(message.localId!)" @activate="rowAction(message.localId!, action)">{{ action === 'retry' ? 'Повторить' : 'Убрать' }}</Button>
          </div>
        </li>
      </ol>
    </div>
    <div v-if="draftError || scopeError || bad || modelError || retryableOperation" class="assistant-bad" data-testid="assistant-bad" role="alert">
      <span>{{ draftError || scopeError || bad || modelError }}</span>
      <Button data-testid="assistant-refresh" :disabled="loading" @activate="reload">Обновить</Button>
      <Button v-if="retryableOperation" data-testid="assistant-retry-command" :disabled="retryBusy || busy || modelBusy" @activate="retryPrevious">{{ retryBusy ? 'Проверяю прежнее действие…' : 'Повторить прежнее действие' }}</Button>
      <Button v-if="composer.model_operation" :disabled="modelBusy || retryBusy" @activate="chooseModel(composer.model_operation.model_ref.model_id)">Проверить выбор модели</Button>
      <Button v-if="composer.continuation" :disabled="busy || loading || retryBusy" @activate="send">Проверить отправку</Button>
    </div>
    <form class="assistant-composer" data-testid="assistant-composer" @submit.prevent="send">
      <fieldset v-if="!modern || activeTurn" class="assistant-modes" aria-label="Как отправить сообщение">
        <label><input v-model="mode" type="radio" value="queued" data-testid="assistant-mode-queued" />По очереди</label>
        <label><input v-model="mode" type="radio" value="interrupt" data-testid="assistant-mode-interrupt" />Прервать ответ</label>
      </fieldset>
      <label class="assistant-input-label">
        <span class="assistant-sr">Сообщение Симе</span>
        <textarea ref="input" v-model="draftText" data-testid="assistant-input" placeholder="Сообщение Симе" :rows="modern ? 2 : 3" :disabled="loading || !draftReady || (!conversationId && !draftScoped) || composer.continuation !== null" @input="saveDraft" @keydown.enter="onEnter" @compositionstart="composing = true" @compositionend="composing = false" />
      </label>
      <div class="assistant-send-row">
        <label v-if="modern" class="assistant-model"><span class="assistant-sr">Модель</span><select v-if="(models?.models.length ?? 0) > 1" :value="modelValue" data-testid="assistant-model" :disabled="modelBusy || retryBusy || composer.continuation !== null || composer.model_operation !== null" @change="chooseModel(($event.target as HTMLSelectElement).value)"><option value="" disabled>Выбрать модель</option><option v-for="option in models?.models ?? []" :key="option.model_id" :value="option.model_id" :disabled="!option.available">{{ option.label }}{{ option.available ? '' : ' · недоступна' }}{{ composer.inherited_model_pending_admission && option.model_id === modelValue ? ' · подтверждается' : '' }}</option></select><span v-else data-testid="assistant-model-label">{{ models?.models[0]?.label ?? 'Нет доступной модели' }}{{ composer.inherited_model_pending_admission ? ' · подтверждается' : '' }}</span></label>
        <span v-else class="assistant-hint">{{ activeTurn && mode === 'queued' ? 'Отправится после текущего ответа' : 'Shift + Enter - новая строка' }}</span>
        <Button data-testid="assistant-send" :primary="true" :disabled="busy || retryBusy || loading || modelBusy || composer.model_operation !== null || !draftReady || !conversationAvailable || !modelAllowed || (!draftText.trim() && !composer.continuation)" @activate="send">{{ busy ? 'Отправляю…' : composer.continuation ? 'Продолжить отправку' : 'Отправить' }}</Button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.assistant-panel{display:flex;flex-direction:column;width:100%;height:100%;min-width:0;min-height:0;overflow:hidden;background:var(--desk);color:var(--ink);font:inherit}
.assistant-header{display:flex;align-items:center;justify-content:space-between;gap:var(--space-12);flex:none;padding:var(--space-12) var(--space-16);border-bottom:1px solid var(--line)}
.assistant-header h1{margin:0;font-size:var(--type-title-size);line-height:var(--type-title-line-height);font-weight:600}
.assistant-header [role=status]{font-size:var(--type-small-size);color:var(--muted);white-space:nowrap}
.assistant-conversations{display:flex;flex:none;gap:var(--space-8);padding:var(--space-8) var(--space-16);overflow-x:auto;border-bottom:1px solid var(--line)}
.assistant-conversations :deep(button){max-width:100%;overflow:hidden;text-overflow:ellipsis}
.assistant-feed{flex:1;min-width:0;min-height:0;overflow-y:auto;overflow-x:hidden;padding:var(--space-16);overscroll-behavior:contain}
.assistant-older{display:block;margin:0 auto var(--space-16)}
.assistant-empty{margin:var(--space-24) 0;text-align:center;color:var(--muted)}
.assistant-messages{display:flex;flex-direction:column;gap:var(--space-24);margin:0;padding:0;list-style:none}
.assistant-message{display:flex;flex-direction:column;align-items:stretch;gap:var(--space-12);min-width:0}
.assistant-own{align-self:flex-end;max-width:88%;padding:var(--space-8) var(--space-12);border-radius:var(--radius-18) var(--radius-18) var(--radius-8) var(--radius-18);background:var(--tint);color:var(--ink);white-space:pre-wrap;overflow-wrap:anywhere}
.assistant-message :deep(.assistant-reply){min-width:0;width:100%;line-height:var(--type-body-line-height);overflow-wrap:anywhere}
.assistant-message :deep(.assistant-reply > :first-child){margin-top:0}
.assistant-message :deep(.assistant-reply > :last-child){margin-bottom:0}
.assistant-message :deep(.assistant-reply p),.assistant-message :deep(.assistant-reply ul),.assistant-message :deep(.assistant-reply ol),.assistant-message :deep(.assistant-reply blockquote){margin:0 0 var(--space-12)}
.assistant-message :deep(.assistant-reply ul),.assistant-message :deep(.assistant-reply ol){padding-left:var(--space-24)}
.assistant-message :deep(.assistant-reply li + li){margin-top:var(--space-4)}
.assistant-message :deep(.assistant-reply h1),.assistant-message :deep(.assistant-reply h2),.assistant-message :deep(.assistant-reply h3),.assistant-message :deep(.assistant-reply h4),.assistant-message :deep(.assistant-reply h5),.assistant-message :deep(.assistant-reply h6){font-size:var(--type-title-size);line-height:var(--type-title-line-height);margin:var(--space-16) 0 var(--space-8);font-weight:600}
.assistant-message :deep(.assistant-reply blockquote){padding-left:var(--space-12);border-left:2px solid var(--edge);color:var(--muted)}
.assistant-message :deep(.assistant-reply code){font-family:var(--font-mono);font-size:var(--type-code-size);background:var(--line);border-radius:var(--radius-8);padding:0 var(--space-4)}
.assistant-message :deep(.assistant-reply pre){max-width:100%;overflow-x:auto;white-space:pre;overflow-wrap:normal;margin:0 0 var(--space-12);padding:var(--space-12);border-radius:var(--radius-12);background:var(--line);line-height:var(--type-code-line-height)}
.assistant-message :deep(.assistant-reply pre code){padding:0;background:none;border-radius:0}
.assistant-message :deep(.assistant-reply table){display:block;max-width:100%;overflow-x:auto;border-collapse:collapse;margin:0 0 var(--space-12)}
.assistant-message :deep(.assistant-reply th),.assistant-message :deep(.assistant-reply td){padding:var(--space-8);border:1px solid var(--edge);text-align:left}
.assistant-row-meta{display:flex;align-items:center;flex-wrap:wrap;gap:var(--space-8);font-size:var(--type-small-size);color:var(--muted)}
.assistant-row-meta :deep(button){height:var(--control-icon);font-size:var(--type-small-size)}
.assistant-row-error{color:var(--warn);overflow-wrap:anywhere}
.assistant-bad{display:flex;align-items:center;gap:var(--space-8);padding:var(--space-8) var(--space-16);color:var(--warn);border-top:1px solid var(--line);font-size:var(--type-small-size)}
.assistant-bad span{flex:1;min-width:0;overflow-wrap:anywhere}
.assistant-composer{display:flex;flex-direction:column;gap:var(--space-8);flex:none;padding:var(--space-12) var(--space-16);border-top:1px solid var(--line);background:var(--desk)}
.assistant-modes{display:flex;flex-wrap:wrap;gap:var(--space-12);margin:0;padding:0;border:0;font-size:var(--type-small-size);color:var(--muted)}
.assistant-modes label{display:flex;align-items:center;gap:var(--space-4);cursor:pointer}
.assistant-modes input{margin:0;accent-color:var(--accent)}
.assistant-input-label{display:block;min-width:0}
.assistant-input-label textarea{display:block;box-sizing:border-box;resize:vertical;min-height:72px;max-height:144px;width:100%;margin:0;padding:var(--space-8) var(--space-12);font:inherit;line-height:var(--type-body-line-height);color:var(--ink);background:var(--glass-strong);border:1px solid var(--edge);border-radius:var(--radius-12)}
.assistant-input-label textarea::placeholder{color:var(--muted)}
.assistant-input-label textarea:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.assistant-send-row{display:flex;align-items:center;justify-content:space-between;gap:var(--space-8)}
.assistant-hint{min-width:0;font-size:var(--type-small-size);color:var(--muted)}
.assistant-sr{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
@media(max-height:480px){.assistant-input-label textarea{min-height:56px;max-height:88px}.assistant-composer{padding-top:var(--space-8);padding-bottom:var(--space-8)}.assistant-hint{display:none}.assistant-send-row{justify-content:flex-end}}
.assistant-model{display:flex;align-items:center;min-width:0;max-width:70%;font-size:var(--type-small-size);color:var(--muted)}
.assistant-model select{max-width:100%;font:inherit;color:var(--ink);background:transparent;border:1px solid var(--line);border-radius:var(--radius-8);padding:var(--space-4) var(--space-8)}
.assistant-compact .assistant-composer{padding:var(--space-8) var(--space-12);gap:var(--space-8)}
.assistant-compact .assistant-input-label textarea{min-height:52px;max-height:180px;resize:vertical}
.assistant-compact .assistant-send-row{justify-content:space-between;gap:var(--space-8)}
.assistant-compact .assistant-feed{padding-top:var(--space-8)}
</style>

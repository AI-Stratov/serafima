import {formatError} from '../errors';
import type {TrayStoreState} from '../state';
import type {TextTurnRecord, TrayTransport} from '../types';

const POLL_INTERVAL_MS = 350;
const MAX_CONSECUTIVE_ERRORS = 3;

type Delivery =
  | {kind: 'confirmed'; turnId: string}
  | {kind: 'blocked'; error: string}
  | {kind: 'deleted'};

interface PendingRequest {
  localId: string | null;
  conversationId: string;
  early: Map<string, Delivery>;
}

function deliveryEvent(payload: unknown): {localId: string; delivery: Delivery} | null {
  if (!payload || typeof payload !== 'object' || !('local_id' in payload) || typeof payload.local_id !== 'string' || !('kind' in payload)) return null;
  const localId = payload.local_id;
  if (payload.kind === 'blocked') {
    const error = 'error' in payload && typeof payload.error === 'string' ? payload.error : 'Не удалось отправить запрос';
    return {localId, delivery: {kind: 'blocked', error}};
  }
  if (payload.kind === 'deleted') return {localId, delivery: {kind: 'deleted'}};
  if (payload.kind !== 'confirmed' || !('receipt' in payload)) return null;
  const receipt = payload.receipt;
  if (!receipt || typeof receipt !== 'object' || !('turn_id' in receipt) || typeof receipt.turn_id !== 'string') return null;
  return {localId, delivery: {kind: 'confirmed', turnId: receipt.turn_id}};
}

export class PromptRequest {
  private request: PendingRequest | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private inFlight: Promise<void> | null = null;
  private failures = 0;
  private lastStreamSeq = 0;
  private disposed = false;

  constructor(
    private readonly transport: TrayTransport,
    private readonly state: TrayStoreState,
    private readonly notify: () => void,
    private readonly setNotice: (text: string | null) => void,
    private readonly restorePresence: () => void,
  ) {}

  async submit(text: string): Promise<void> {
    const prompt = text.trim();
    if (!prompt || this.request || this.disposed) return;
    const request: PendingRequest = {conversationId: this.state.defaultConversationId, localId: null, early: new Map()};
    this.request = request;
    this.state.activePrompt = prompt;
    this.state.presence = 'thinking';
    this.state.error = null;
    this.setNotice(null);
    this.notify();
    try {
      const {local_id} = await this.transport.textSubmit(request.conversationId, prompt);
      if (this.request !== request) return;
      request.localId = local_id;
      if (this.state.draft.trim() === prompt) this.state.draft = '';
      const early = request.early.get(local_id);
      request.early.clear();
      if (early) this.acceptDelivery(early);
      await this.poll();
    } catch (error) {
      if (this.request === request) this.endWithError(formatError(error));
    }
    this.notify();
  }

  async cancel(): Promise<void> {
    const request = this.request;
    const turnId = this.state.activeTurnId;
    if (!request || !turnId) return;
    try {
      await this.transport.textCancel(request.conversationId, turnId);
      if (request === this.request) this.setNotice('Останавливаю выполнение');
    } catch (error) {
      if (request === this.request) this.state.error = formatError(error);
    }
    this.notify();
  }

  async handleEvent(payload: unknown): Promise<void> {
    const request = this.request;
    const event = request && deliveryEvent(payload);
    if (!request || !event) return;
    if (request.localId === null) {
      if (request.early.get(event.localId)?.kind !== 'confirmed') request.early.set(event.localId, event.delivery);
      return;
    }
    if (request.localId !== event.localId) return;
    this.acceptDelivery(event.delivery);
    if (event.delivery.kind === 'confirmed') await this.retry();
  }

  handleStreamEvent(payload: unknown): void {
    const request = this.request;
    if (!request || !payload || typeof payload !== 'object') return;
    const raw = payload as {
      conversation_id?: unknown;
      turn_id?: unknown;
      delta?: unknown;
      seq?: unknown;
      reset?: unknown;
      done?: unknown;
    };
    if (typeof raw.turn_id !== 'string' || !raw.turn_id) return;
    if (raw.conversation_id !== undefined && raw.conversation_id !== request.conversationId) return;
    if (this.state.activeTurnId && raw.turn_id !== this.state.activeTurnId) return;
    const seq = typeof raw.seq === 'number' && Number.isFinite(raw.seq) ? raw.seq : 0;
    if (seq > 0 && seq <= this.lastStreamSeq && !raw.reset) return;
    if (seq > 0) this.lastStreamSeq = seq;
    const delta = typeof raw.delta === 'string' ? raw.delta : '';
    const reset = Boolean(raw.reset);
    const done = Boolean(raw.done);
    if (!delta && !reset && !done) return;
    const prev = this.state.reply && this.state.reply.turnId === raw.turn_id ? this.state.reply.text : '';
    const nextText = reset ? delta : prev + delta;
    if (!nextText && !done) return;
    this.state.reply = {
      turnId: raw.turn_id,
      prompt: this.state.activePrompt ?? '',
      text: nextText,
      state: 'streaming',
    };
    this.notify();
  }

  private acceptDelivery(delivery: Delivery): void {
    if (this.state.activeTurnId) return;
    if (delivery.kind === 'confirmed') {
      this.state.activeTurnId = delivery.turnId;
      this.state.blockedPrompt = null;
      this.notify();
    } else if (delivery.kind === 'blocked') {
      this.block(delivery.error);
    } else {
      this.endWithError('Запрос удалён из очереди');
    }
  }

  private block(error: string): void {
    this.stopTimer();
    this.state.blockedPrompt = {message: formatError(error), action: null};
    this.state.textPollError = null;
    this.notify();
  }

  async resolveBlocked(action: 'retry' | 'discard'): Promise<void> {
    const request = this.request;
    const blocked = this.state.blockedPrompt;
    if (!request?.localId || !blocked || blocked.action) return;
    const operation = {...blocked, action};
    this.state.blockedPrompt = operation;
    this.notify();
    try {
      if (action === 'retry') await this.transport.textRetry(request.localId);
      else await this.transport.textDiscard(request.localId);
      if (request !== this.request || this.state.blockedPrompt?.action !== action) return;
      this.state.blockedPrompt = null;
      if (action === 'retry') {
        await this.retry();
      } else {
        if (!this.state.draft) this.state.draft = this.state.activePrompt ?? '';
        this.finish();
        this.setNotice('Запрос убран из очереди');
      }
    } catch (error) {
      if (request !== this.request || this.state.blockedPrompt?.action !== action) return;
      this.state.blockedPrompt = {action: null, message: formatError(error)};
    }
    this.notify();
  }

  async retry(): Promise<void> {
    this.failures = 0;
    this.state.textPollError = null;
    this.notify();
    await this.poll();
  }

  private stopTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  private poll(): Promise<void> {
    if (this.inFlight) return this.inFlight;
    const request = this.request;
    if (!request?.localId || this.disposed || this.state.textPollError || this.state.blockedPrompt) return Promise.resolve();
    this.stopTimer();
    this.inFlight = this.read(request, request.localId).finally(() => {
      this.inFlight = null;
      if (this.request?.localId && !this.state.textPollError && !this.state.blockedPrompt && !this.disposed) {
        this.timer = setTimeout(() => void this.poll(), POLL_INTERVAL_MS);
      }
    });
    return this.inFlight;
  }

  private async read(request: PendingRequest, localId: string): Promise<void> {
    try {
      if (!this.state.activeTurnId) {
        const snapshot = await this.transport.textSnapshot();
        if (this.request !== request) return;
        if (!this.state.activeTurnId) {
          const command = snapshot.commands?.find(item => item.local_id === localId);
          if (command?.state === 'confirmed' && command.receipt?.turn_id) {
            this.acceptDelivery({kind: 'confirmed', turnId: command.receipt.turn_id});
          } else if (command?.state === 'blocked') {
            this.block(command.error || 'Не удалось отправить запрос');
            return;
          } else if (snapshot.commands && !command) {
            throw new Error('Не удалось найти квитанцию запроса');
          }
        }
      }
      const turnId = this.state.activeTurnId;
      if (turnId) {
        const turn = await this.transport.textReadTurn(request.conversationId, turnId);
        if (this.request !== request) return;
        if (!turn || turn.turn_id !== turnId) throw new Error('Не удалось получить состояние ответа');
        this.applyTurn(turn);
      }
      this.failures = 0;
    } catch (error) {
      if (this.request === request && ++this.failures >= MAX_CONSECUTIVE_ERRORS) this.state.textPollError = formatError(error);
    }
    this.notify();
  }

  private applyTurn(turn: TextTurnRecord): void {
    if (turn.state === 'queued' || turn.state === 'accepted' || turn.state === 'running') return;
    if (turn.state === 'answered' && turn.reply) {
      this.state.reply = {turnId: turn.turn_id, prompt: turn.prompt ?? this.state.activePrompt ?? '', text: turn.reply.text, state: 'answered'};
    } else if (turn.state === 'failed') {
      this.state.error = turn.error ? formatError(turn.error) : 'Не удалось получить ответ';
    } else if (turn.state === 'interrupted') {
      this.setNotice('Выполнение запроса прервано');
    } else if (turn.state === 'cancelled') {
      this.setNotice('Запрос остановлен');
    } else {
      throw new Error('Не удалось прочитать ответ сервера');
    }
    this.finish();
  }

  private endWithError(message: string): void {
    if (!this.state.draft && this.state.activePrompt) this.state.draft = this.state.activePrompt;
    this.state.error = message;
    this.finish();
    this.notify();
  }

  private finish(): void {
    this.stopTimer();
    this.request = null;
    this.state.blockedPrompt = null;
    this.state.activeTurnId = null;
    this.state.activePrompt = null;
    this.state.textPollError = null;
    this.failures = 0;
    this.lastStreamSeq = 0;
    this.restorePresence();
  }

  dispose(): void {
    this.disposed = true;
    this.request = null;
    this.stopTimer();
  }
}


import type {TextEntry, TextOutboxCommand} from './text';

export type PanelMessage = {
  readonly turnId: string | null;
  readonly localId: string | null;
  readonly mine: boolean;
  readonly text: string | null;
  readonly reply: string | null;
  readonly state: string;
  readonly cancelRequested: boolean;
  readonly error: string | null;
};

export function shouldSend(shiftKey: boolean, composing: boolean): boolean {
  return !shiftKey && !composing;
}

export function activeTurnOf(entries: readonly TextEntry[]): TextEntry | null {
  let active: TextEntry | null = null;
  for (const entry of entries) {
    if (entry.state === 'running' && (active === null || entry.accepted_seq < active.accepted_seq)) {
      active = entry;
    }
  }
  return active;
}

export function queuedTurnOf(entries: readonly TextEntry[]): TextEntry | null {
  let queued: TextEntry | null = null;
  for (const entry of entries) {
    if (entry.state === 'queued' && !entry.cancel_requested && (queued === null || entry.accepted_seq < queued.accepted_seq)) {
      queued = entry;
    }
  }
  return queued;
}

export function outboxActions(state: TextOutboxCommand['state']): readonly ('retry' | 'discard')[] {
  return state === 'blocked' ? ['retry', 'discard'] : [];
}

export function receiptTurnId(receipt: unknown): string | null {
  if (typeof receipt === 'object' && receipt !== null && 'turn_id' in receipt) {
    const value = (receipt as Record<string, unknown>)['turn_id'];
    if (typeof value === 'string') {
      return value;
    }
  }
  return null;
}

function entryInputId(entry: TextEntry): string | null {
  return entry.trigger.kind === 'user_input' ? entry.trigger.input_id : null;
}



function ownTexts(commands: readonly TextOutboxCommand[]): ReadonlyMap<string, string> {
  const texts = new Map<string, string>();
  for (const command of commands) {
    if (command.mutation['op'] !== 'submit') {
      continue;
    }
    const text = typeof command.mutation['text'] === 'string' ? command.mutation['text'] : null;
    if (text === null) {
      continue;
    }
    const inputId = command.mutation['input_id'];
    if (typeof inputId === 'string' && inputId !== '') {
      texts.set(inputId, text);
    }
    const turnId = receiptTurnId(command.receipt);
    if (turnId !== null) {
      texts.set(turnId, text);
    }
  }
  return texts;
}

export function mergeTurns(
  entries: readonly TextEntry[],
  commands: readonly TextOutboxCommand[],
  conversationId: string,
): PanelMessage[] {
  const sentTexts = ownTexts(commands);
  const visible = entries.filter(entry => entry.conversation_id === conversationId);
  const seenTurns = new Set(visible.map(entry => entry.turn_id));
  const seenInputs = new Set(visible.map(entryInputId).filter((id): id is string => id !== null));
  const messages: PanelMessage[] = visible.map(entry => {
    const trigger = entry.trigger;
    const mine = trigger.kind === 'user_input';
    const inputId = entryInputId(entry);
    const text = mine
      ? sentTexts.get(entry.turn_id) ?? (inputId !== null ? sentTexts.get(inputId) : undefined) ?? trigger.text
      : null;
    return {
      turnId: entry.turn_id,
      localId: null,
      mine,
      text,
      reply: entry.reply?.text ?? null,
      state: entry.state,
      cancelRequested: entry.cancel_requested,
      error: entry.error?.message ?? null,
    };
  });
  for (const command of commands) {
    if (command.mutation['op'] !== 'submit' || command.mutation['conversation_id'] !== conversationId) {
      continue;
    }
    const inputId = typeof command.mutation['input_id'] === 'string' ? command.mutation['input_id'] : '';
    const turnId = receiptTurnId(command.receipt);
    if ((turnId !== null && seenTurns.has(turnId)) || seenInputs.has(inputId)) {
      continue;
    }
    messages.push({
      turnId,
      localId: command.local_id,
      mine: true,
      text: typeof command.mutation['text'] === 'string' ? command.mutation['text'] : null,
      reply: null,
      state: command.state,
      cancelRequested: false,
      error: command.error,
    });
  }
  return messages;
}

export function draftScopeKey(conversationId: string): string {
  return `assistant:${conversationId}`;
}

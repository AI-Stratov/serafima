import {formatError} from './errors';
import {cardActionTarget, type TrayStoreState} from './state';
import type {
  ActionGateRequest,
  ActionGateResponse,
  GitLabReactEmoji,
  SuggestionCard,
  TrayTransport,
} from './types';

export interface ActionGateHost {
  readonly transport: TrayTransport;
  readonly state: TrayStoreState;
  beginPreview(): number;
  currentPreview(seq: number): boolean;
  syncPopoverPin(): Promise<void>;
  setNotice(text: string | null): void;
  notify(): void;
}

async function runPreview(
  host: ActionGateHost,
  card: SuggestionCard,
  request: ActionGateRequest,
  executedNotice: string,
): Promise<ActionGateResponse | null> {
  const seq = host.beginPreview();
  if (!host.transport.actionGate) {
    host.state.error = 'Предпросмотр черновика недоступен';
    host.notify();
    return null;
  }
  host.state.error = null;
  try {
    const response = await host.transport.actionGate(request);
    if (!host.currentPreview(seq)) return null;
    if (response.executed || response.status === 'executed') {
      host.state.actionDraft = null;
      await host.syncPopoverPin();
      if (host.currentPreview(seq)) host.setNotice(executedNotice);
    } else if (response.draft) {
      host.state.actionDraft = {
        cardId: card.suggestion_id,
        response,
        pending: null,
        error: null,
      };
      await host.syncPopoverPin();
    } else {
      host.state.error = 'Сервер не вернул черновик - попробуй ещё раз';
      host.notify();
      return null;
    }
    if (!host.currentPreview(seq)) return null;
    host.notify();
    return response;
  } catch (err) {
    if (!host.currentPreview(seq)) return null;
    host.state.error = formatError(err);
    host.notify();
    return null;
  }
}

export async function previewCardCommentAction(
  host: ActionGateHost,
  card: SuggestionCard,
  body: string,
): Promise<ActionGateResponse | null> {
  const cleanBody = body.trim();
  if (!cleanBody) {
    host.state.error = 'Текст комментария пуст';
    host.notify();
    return null;
  }
  const target = cardActionTarget(card);
  if (!target) {
    host.state.error = 'Комментарий недоступен для этой карточки';
    host.notify();
    return null;
  }
  const request: ActionGateRequest = {
    source_kind: target.kind,
    action_kind: target.kind === 'jira' ? 'issue_comment' : 'mr_comment',
    operation: 'preview',
    target: target.target,
    body: cleanBody,
  };
  if (card.project_key?.trim()) {
    request.project_key = card.project_key.trim();
  }
  const notice = `Комментарий отправлен в ${target.kind === 'jira' ? target.target : 'GitLab MR'}`;
  return await runPreview(host, card, request, notice);
}

export async function previewGitLabReactAction(
  host: ActionGateHost,
  card: SuggestionCard,
  emoji: GitLabReactEmoji,
): Promise<ActionGateResponse | null> {
  const target = cardActionTarget(card);
  if (!target || target.kind !== 'gitlab') {
    host.state.error = 'Реакция недоступна для этой карточки';
    host.notify();
    return null;
  }
  const request: ActionGateRequest = {
    source_kind: 'gitlab',
    action_kind: 'mr_react',
    operation: 'preview',
    target: target.target,
    emoji,
  };
  if (card.project_key?.trim()) {
    request.project_key = card.project_key.trim();
  }
  return await runPreview(host, card, request, 'Реакция поставлена в GitLab MR');
}

export async function rewriteActionDraftAction(
  host: ActionGateHost,
  instruction: string,
): Promise<ActionGateResponse | null> {
  const active = host.state.actionDraft;
  const draft = active?.response.draft;
  const clean = instruction.trim();
  if (!active || active.pending || !draft || draft.action_kind === 'mr_react' || !draft.preview_token || !clean || !host.transport.actionGate) {
    return null;
  }
  active.pending = 'rewrite';
  active.error = null;
  host.notify();
  try {
    const request: ActionGateRequest = {
      source_kind: draft.source_kind,
      action_kind: draft.action_kind,
      operation: 'rewrite',
      target: draft.target,
      preview_token: draft.preview_token,
      rewrite_instruction: clean,
    };
    if (draft.project_key) {
      request.project_key = draft.project_key;
    }
    const next = await host.transport.actionGate(request);
    if (host.state.actionDraft !== active) return null;
    active.pending = null;
    if (next.executed || next.status === 'executed') {
      host.state.actionDraft = null;
      await host.syncPopoverPin();
      host.setNotice('Действие отправлено');
    } else if (next.draft) {
      host.state.actionDraft = {
        cardId: active.cardId,
        response: next,
        pending: null,
        error: null,
      };
    } else {
      host.state.actionDraft = null;
      await host.syncPopoverPin();
      host.setNotice('Черновик закрыт');
    }
    host.notify();
    return next;
  } catch (err) {
    if (host.state.actionDraft === active) {
      active.pending = null;
      host.state.actionDraft.error = formatError(err);
    }
    host.notify();
    return null;
  }
}

export async function confirmActionDraftAction(
  host: ActionGateHost,
): Promise<ActionGateResponse | null> {
  const active = host.state.actionDraft;
  const draft = active?.response.draft;
  if (!active || active.pending || !draft || !draft.preview_token || !host.transport.actionGate) {
    return null;
  }
  active.pending = 'confirm';
  active.error = null;
  host.notify();
  try {
    const request: ActionGateRequest = {
      source_kind: draft.source_kind,
      action_kind: draft.action_kind,
      operation: 'confirm',
      target: draft.target,
      preview_token: draft.preview_token,
      content_hash: draft.content_hash,
    };
    if (draft.project_key) {
      request.project_key = draft.project_key;
    }
    if (draft.payload.body) {
      request.body = draft.payload.body;
    }
    if (draft.payload.emoji) {
      request.emoji = draft.payload.emoji;
    }
    const next = await host.transport.actionGate(request);
    if (host.state.actionDraft !== active) return null;
    active.pending = null;
    if (next.executed || next.status === 'executed') {
      const label =
        draft.action_kind === 'mr_react'
          ? 'Реакция поставлена в GitLab MR'
          : `Комментарий отправлен в ${draft.target_label || draft.target}`;
      host.state.actionDraft = null;
      await host.syncPopoverPin();
      host.setNotice(label);
    } else if (next.draft) {
      host.state.actionDraft = {
        cardId: active.cardId,
        response: next,
        pending: null,
        error: null,
      };
    } else {
      host.state.actionDraft = null;
      await host.syncPopoverPin();
      host.setNotice('Черновик закрыт');
    }
    host.notify();
    return next;
  } catch (err) {
    if (host.state.actionDraft === active) {
      active.pending = null;
      host.state.actionDraft.error = formatError(err);
    }
    host.notify();
    return null;
  }
}

export async function cancelActionDraftAction(host: ActionGateHost): Promise<void> {
  const active = host.state.actionDraft;
  if (active?.pending) return;
  const draft = active?.response.draft;
  host.state.actionDraft = null;
  await host.syncPopoverPin();
  host.notify();
  if (draft?.preview_token && host.transport.actionGate) {
    const request: ActionGateRequest = {
      source_kind: draft.source_kind,
      action_kind: draft.action_kind,
      operation: 'cancel',
      target: draft.target,
      preview_token: draft.preview_token,
    };
    await host.transport.actionGate(request).catch(() => {});
  }
}

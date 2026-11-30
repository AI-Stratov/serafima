import {describe, expect, it, vi} from 'vitest';
import {TrayController} from '../../front/src/tray/client';
import {clearLocalDiagnostics, formatDegradedReason, formatError, getLocalDiagnostics} from '../../front/src/tray/errors';
import {makeMockTransport} from './mockTransport';
import type {ActionGateResponse, SuggestionCard} from '../../front/src/tray/types';

describe('preview ordering and diagnostic boundary', () => {
  it.each(['success', 'failure'])('ignores a superseded preview %s', async outcome => {
    let resolve!: (response: ActionGateResponse) => void;
    let reject!: (reason: Error) => void;
    const first = new Promise<ActionGateResponse>((yes, no) => { resolve = yes; reject = no; });
    const mock = makeMockTransport();
    const actionGate = vi.fn(mock.transport.actionGate!).mockReturnValueOnce(first);
    const controller = new TrayController({...mock.transport, actionGate});
    const card: SuggestionCard = {
      title: 'OPS-17', suggestion_id: 'card', source_kind: 'jira', urgency: 'normal',
      summary: '', why_now: '', evidence_links: [{label: 'OPS-17', url: 'https://jira.example/browse/OPS-17'}],
    };
    const outdated = controller.previewCardComment(card, 'Первый');
    await controller.previewCardComment(card, 'Второй');
    if (outcome === 'success') resolve({
      status: 'executed', executed: true, policy_mode: 'auto', draft: null, critic: null,
      escalation_reason: null, receipt: null,
    });
    else reject(new Error('outdated'));
    expect(await outdated).toBeNull();
    expect(controller.state.actionDraft?.response.draft?.preview_text).toBe('Второй');
    expect(controller.state.error).toBeNull();
    controller.dispose();
  });

  it('keeps unknown errors out of the interface and removes credentials from diagnostics', () => {
    clearLocalDiagnostics();
    const raw = 'driver failed https://name:sample@host/path?q=private Authorization: Bearer sensitive.key token="one two"';
    expect(formatError(new Error(raw))).toBe('Не удалось выполнить действие - попробуй ещё раз');
    expect(formatDegradedReason(raw)).toBe('Источник временно недоступен - проверь настройки подключения');
    for (const {detail} of getLocalDiagnostics()) {
      expect(detail).not.toMatch(/name:sample|private|sensitive|one two/);
      expect(detail).toContain('[redacted]');
    }
    expect(formatError({code: 'forbidden'})).toContain('прав');
    expect(formatDegradedReason('bad_mr_url')).toContain('GitLab');
    expect(formatError({code: 'rewrite_failed'})).toContain('пересобрать');
    expect(formatError('telegram_chat_not_allowed')).toContain('чат');
    expect(formatError('sentry_auth_failed')).toContain('токен');
    expect(formatError('trust_tier_rejected')).toContain('память');
  });
});

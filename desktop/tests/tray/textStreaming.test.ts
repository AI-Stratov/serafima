import {describe, expect, it, vi} from 'vitest';
import {TrayController} from '../../front/src/tray/client';
import type {TrayTransport} from '../../front/src/tray/types';

describe('text streaming events', () => {
  it('updates live reply on tray://text-stream and finalizes with answered text', async () => {
    const handlers: Array<(name: string, payload: unknown) => void> = [];
    const transport = {
      getState: vi.fn(),
      getFeed: vi.fn(),
      getSources: vi.fn(),
      saveGitLab: vi.fn(),
      removeGitLab: vi.fn(),
      checkGitLab: vi.fn(),
      configureGitLabWatch: vi.fn(),
      confirmGitLabReview: vi.fn(),
      saveJira: vi.fn(),
      removeJiraToken: vi.fn(),
      checkJira: vi.fn(),
      pollJiraNow: vi.fn(),
      mutateCard: vi.fn(),
      sendFeedback: vi.fn(),
      setQuiet: vi.fn(),
      listRules: vi.fn(),
      toggleRule: vi.fn(),
      upsertRule: vi.fn(),
      savePrefs: vi.fn(),
      openUrl: vi.fn(),
      hide: vi.fn(),
      setPinned: vi.fn(),
      textSnapshot: vi.fn(async () => ({
        connected: true,
        commands: [{local_id: 'loc-1', state: 'confirmed' as const, receipt: {turn_id: 'turn-1'}}],
      })),
      textSubmit: vi.fn(async () => ({local_id: 'loc-1'})),
      textCancel: vi.fn(),
      textRetry: vi.fn(),
      textDiscard: vi.fn(),
      textReadTurn: vi.fn(async () => ({turn_id: 'turn-1', state: 'running'})),
      onEvent: vi.fn(async (h: (name: string, payload: unknown) => void) => {
        handlers.push(h);
        return () => {};
      }),
    } satisfies TrayTransport;

    const controller = new TrayController(transport);
    await controller.subscribeEvents();
    await controller.submitPrompt('Привет');
    expect(controller.state.activeTurnId).toBe('turn-1');

    const emit = handlers[0]!;
    emit('tray://text-stream', {
      conversation_id: 'default',
      turn_id: 'turn-1',
      delta: 'Привет, ',
      seq: 1,
      reset: true,
      done: false,
    });
    expect(controller.state.reply?.text).toBe('Привет, ');
    expect(controller.state.reply?.state).toBe('streaming');

    emit('tray://text-stream', {
      conversation_id: 'default',
      turn_id: 'turn-1',
      delta: 'чем помочь?',
      seq: 2,
      reset: false,
      done: false,
    });
    expect(controller.state.reply?.text).toBe('Привет, чем помочь?');

    // Duplicate or out-of-order seq is ignored.
    emit('tray://text-stream', {
      conversation_id: 'default',
      turn_id: 'turn-1',
      delta: 'DUPLICATE',
      seq: 2,
      reset: false,
      done: false,
    });
    expect(controller.state.reply?.text).toBe('Привет, чем помочь?');

    // Final groundedness-verified answer replaces streaming text.
    transport.textReadTurn.mockResolvedValueOnce({
      turn_id: 'turn-1',
      state: 'answered',
      prompt: 'Привет',
      reply: {reply_id: 'r-1', text: 'Итоговый проверенный ответ.'},
    } as never);
    await controller.pollActiveTurn();
    expect(controller.state.reply?.text).toBe('Итоговый проверенный ответ.');
    expect(controller.state.reply?.state).toBe('answered');
    controller.dispose();
  });
});

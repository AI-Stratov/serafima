import {afterEach, describe, expect, it, vi} from 'vitest';
import {TrayController} from '../../front/src/tray/client';
import type {OutboxCommand, TextTurnRecord, TrayFeedResponse} from '../../front/src/tray/types';
import {makeMockTransport} from './mockTransport';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return {promise, resolve};
}

function confirmed(id: string, turnId: string) {
  return {kind: 'confirmed', local_id: id, receipt: {turn_id: turnId}};
}

const pending = {connected: true, commands: [{local_id: 'loc-1', state: 'pending'} satisfies OutboxCommand]};
const answer = {state: 'answered', turn_id: 'turn-1', reply: {reply_id: 'reply', text: 'Ответ'}};

afterEach(() => vi.useRealTimers());

describe('tray prompt receipts', () => {
  it('tracks only its local receipt through sent, other confirmed turns and delayed confirmation', async () => {
    vi.useFakeTimers();
    const snapshot = vi.fn(async () => pending);
    const read = vi.fn(async () => answer);
    const mock = makeMockTransport({textSnapshot: snapshot, textReadTurn: read});
    const controller = new TrayController(mock.transport);
    await controller.submitPrompt('Одинаковый вопрос');
    await controller.handleEvent('ui://text-event', {kind: 'sent', local_id: 'loc-1'});
    await controller.handleEvent('ui://text-event', confirmed('another', 'older'));
    await vi.advanceTimersByTimeAsync(1100);
    await controller.submitPrompt('Одинаковый вопрос');
    expect(mock.calls.filter(x => x.method === 'textSubmit')).toHaveLength(1);
    expect(snapshot.mock.calls.length).toBeGreaterThan(2);
    expect(read).not.toHaveBeenCalled();
    await controller.handleEvent('ui://text-event', confirmed('loc-1', 'turn-1'));
    expect(read).toHaveBeenCalledWith('default', 'turn-1');
    expect(controller.state.reply?.text).toBe('Ответ');
    expect(vi.getTimerCount()).toBe(0);
    controller.dispose();
  });

  it('retains an early confirmation even if native terminal cleanup precedes the submit response', async () => {
    const admission = deferred<{local_id: string}>();
    const controller = new TrayController(makeMockTransport({textSubmit: () => admission.promise, textReadTurn: async () => answer}).transport);
    const submit = controller.submitPrompt('Запрос');
    await controller.handleEvent('ui://text-event', confirmed('loc-1', 'turn-1'));
    await controller.handleEvent('ui://text-event', {kind: 'deleted', local_id: 'loc-1'});
    admission.resolve({local_id: 'loc-1'});
    await submit;
    expect(controller.state.reply?.turnId).toBe('turn-1');
    controller.dispose();
  });

  it('rejects overlapping reads, pauses after consecutive errors, then resumes without resubmitting', async () => {
    vi.useFakeTimers();
    const slow = deferred<TextTurnRecord | null>();
    const read = vi.fn(async (): Promise<TextTurnRecord | null> => { throw new Error('Нет ответа'); })
      .mockReturnValueOnce(slow.promise);
    const mock = makeMockTransport({textSnapshot: async () => pending, textReadTurn: read});
    const controller = new TrayController(mock.transport);
    await controller.submitPrompt('Запрос');
    const event = controller.handleEvent('ui://text-event', confirmed('loc-1', 'turn-1'));
    const duplicate = controller.pollActiveTurn();
    await vi.advanceTimersByTimeAsync(1400);
    expect(read).toHaveBeenCalledTimes(1);
    slow.resolve({state: 'running', turn_id: 'turn-1'});
    await Promise.all([event, duplicate]);
    await vi.advanceTimersByTimeAsync(3500);
    expect(read).toHaveBeenCalledTimes(4);
    expect(controller.state.textPollError).toBeTruthy();
    read.mockResolvedValueOnce(answer);
    await controller.pollActiveTurn();
    expect(controller.state.reply?.text).toBe('Ответ');
    expect(controller.state.textPollError).toBeNull();
    expect(mock.calls.filter(x => x.method === 'textSubmit')).toHaveLength(1);
    controller.dispose();
  });

  it('retries the blocked outbox entry and releases its composer only after discard or delete', async () => {
    const retry = vi.fn().mockRejectedValueOnce(new Error('Нет связи')).mockResolvedValue(undefined);
    const discard = vi.fn(async () => {});
    const mock = makeMockTransport({textSnapshot: async () => pending, textRetry: retry, textDiscard: discard});
    const controller = new TrayController(mock.transport);
    const blocked = {kind: 'blocked', local_id: 'loc-1', error: 'Запрос отклонён'};
    await controller.submitPrompt('Первый');
    await controller.handleEvent('ui://text-event', blocked);
    await controller.submitPrompt('Второй');
    expect(mock.calls.filter(x => x.method === 'textSubmit')).toHaveLength(1);
    await controller.resolveBlockedPrompt('retry');
    expect(controller.state.blockedPrompt?.action).toBeNull();
    await controller.resolveBlockedPrompt('retry');
    expect(retry).toHaveBeenLastCalledWith('loc-1');
    expect(controller.state.blockedPrompt).toBeNull();
    await controller.handleEvent('ui://text-event', blocked);
    await controller.resolveBlockedPrompt('discard');
    expect(discard).toHaveBeenCalledWith('loc-1');
    expect(controller.state.draft).toBe('Первый');
    await controller.submitPrompt('Второй');
    await controller.handleEvent('ui://text-event', {kind: 'deleted', local_id: 'loc-1'});
    expect(controller.state.activePrompt).toBeNull();
    expect(mock.calls.filter(x => x.method === 'textSubmit')).toHaveLength(2);
    controller.dispose();
  });
});

describe('tray snapshot order and recovery', () => {
  it('ignores a pull completed after a feed push or a successful mutation', async () => {
    const pull = deferred<TrayFeedResponse>();
    const first: TrayFeedResponse = {cards: [], presence_state: 'idle', quiet_until: null, total_open: 0, quiet_summary: 'старый'};
    const pushed = {...first, quiet_summary: 'новый'};
    const secondPull = deferred<TrayFeedResponse>();
    const getFeed = vi.fn().mockReturnValueOnce(pull.promise).mockReturnValueOnce(secondPull.promise);
    const controller = new TrayController(makeMockTransport({getFeed, mutateCard: async () => pushed}).transport);
    const oldRead = controller.refreshFeed();
    await controller.handleEvent('tray://feed', pushed);
    pull.resolve(first);
    await oldRead;
    expect(controller.state.quietSummary).toBe('новый');
    const late = controller.refreshFeed();
    await controller.actOnCard('s1', 'dismiss');
    secondPull.resolve(first);
    await late;
    expect(controller.state.quietSummary).toBe('новый');
    controller.dispose();
  });

  it('keeps a saved source revision when an older aggregate read completes', async () => {
    const mock = makeMockTransport();
    const initial = await mock.transport.getSources();
    const read = deferred<typeof initial>();
    mock.transport.getSources = vi.fn().mockResolvedValueOnce(initial).mockReturnValueOnce(read.promise);
    const controller = new TrayController(mock.transport);
    await controller.loadSources();
    const late = controller.loadSources();
    await controller.removeGitLab();
    read.resolve(initial);
    await late;
    expect(controller.state.sources?.gitlab?.resource_revision).toBe('g3');
    expect(controller.state.sourcesLoad.kind).toBe('ready');
    controller.dispose();
  });

  it('loads snapshots after a subscription failure and retries a failed initial source load', async () => {
    const mock = makeMockTransport();
    const sources = await mock.transport.getSources();
    const subscribe = vi.fn().mockRejectedValueOnce(new Error('Нет событий')).mockResolvedValue(() => {});
    mock.transport.onEvent = subscribe;
    mock.transport.getSources = vi.fn().mockRejectedValueOnce(new Error('Нет данных')).mockResolvedValue(sources);
    const controller = new TrayController(mock.transport);
    await controller.init();
    expect(controller.state.feedLoad.kind).toBe('ready');
    expect(controller.state.sourcesLoad).toEqual({kind: 'error', message: expect.any(String)});
    expect(controller.state.eventsError).toBeTruthy();
    await Promise.all([controller.subscribeEvents(), controller.subscribeEvents(), controller.loadSources()]);
    expect(subscribe).toHaveBeenCalledTimes(2);
    expect(controller.state.eventsError).toBeNull();
    expect(controller.state.sourcesLoad.kind).toBe('ready');
    controller.dispose();
  });
});

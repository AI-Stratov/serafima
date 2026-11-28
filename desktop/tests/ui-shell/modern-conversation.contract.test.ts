import {describe, expect, it, vi} from 'vitest';
import {UiSdkError, type JsonObject, type UiPluginContext} from '@serafima/ui-sdk';
import {composerDraft, continueSend, jsonDraft, type ComposerDraft} from '../../../plugins/assistant/frontend/src/continuation';
import {effectiveModel, modelState, type ModelState} from '../../../plugins/assistant/frontend/src/models';
import type {AssistantTextClient} from '../../../plugins/assistant/frontend/src/text';
import {NavigationState} from '../../front/src/shell/navigationState';
import {parseClientProfile} from '../../front/src/shell/registry';

const ref = {provider_instance_id: 'assistant', conversation_id: 'chat_a'};
const choice = {model_id: 'x', catalog_revision: 'catalog-1'};
function draft(existing = true, archived = false): ComposerDraft {
  return composerDraft({text: 'Точный текст', model_ref: choice, canonical_ref: existing ? ref : null, continuation: {text: 'Точный текст', mode: 'queued', target_turn_id: null, model_ref: choice, send_operation_key: 'send-fixed', provision: null, resume: null, resume_checked: !archived}});
}
function fixture(options: {newChat?: boolean; archived?: boolean; loseProvisionAck?: boolean; loseAppendAck?: boolean} = {}) {
  let creates = 0; let restores = 0; let appendAttempts = 0;
  const journal = new Map<string, unknown>(); const outbox = new Map<string, unknown>();
  const timeline: string[] = [];
  const query = vi.fn(async (_binding: unknown, name: string) => {
    timeline.push(name);
    if (name === 'home' && options.newChat) return {resource_revision: 'ws1'};
    if (name === 'actions' && options.archived) return {resource_revision: 'ws7', kind: 'conversation', item_id: ref.conversation_id, title: 'Старое название', archived: true, restore: {allowed: true, reason: null}};
    throw new UiSdkError('backend_unavailable', 'Workspace unavailable');
  });
  const command = vi.fn(async (_binding: unknown, _id: string, input: JsonObject, revision: string, key: {operationKey: string}) => {
    timeline.push('command');
    let result = journal.get(key.operationKey);
    if (!result) {
      const action = input['action'] as JsonObject;
      if (action['kind'] === 'conversation_create') {creates += 1; result = {conversation_ref: ref};}
      else {restores += 1; result = {conversation_id: ref.conversation_id}; expect(revision).toBe('ws7');}
      journal.set(key.operationKey, result);
      if (options.loseProvisionAck && creates === 1 && action['kind'] === 'conversation_create') return {operation_id: key.operationKey, status: 'unknown', receipt: null, error: null};
    }
    return {operation_id: key.operationKey, status: 'known', receipt: {result}, error: null};
  });
  const snapshot = {cursor: 1, connected: true, hello: {server_id: 'server', default_conversation_id: ref.conversation_id, conversations: [{conversation_id: ref.conversation_id, title: 'Чат'}]}, commands: [], conversation_provider_instance_id: 'assistant', directory_refresh_supported: true};
  const submit = vi.fn(async (_id, text, _mode, _target, key) => {
    timeline.push('append'); appendAttempts += 1;
    if (outbox.has(key.operationKey)) expect(outbox.get(key.operationKey)).toEqual({text, model: key.modelRef});
    else outbox.set(key.operationKey, {text, model: key.modelRef});
    if (options.loseAppendAck && appendAttempts === 1) throw new Error('process died after durable append');
    return {local_id: 'same-local-id'};
  });
  const ctx = {state: {bindings: {assistant: {endpoint: 'primary', instance_id: 'assistant'}, workspace: {endpoint: 'primary', instance_id: 'workspace'}}}, query, command} as unknown as UiPluginContext;
  const client = {snapshot: async () => snapshot, refreshDirectory: vi.fn(async () => {throw new Error('active issued reference must not refresh Workspace');}), submit} as unknown as AssistantTextClient;
  return {ctx, client, query, command, submit, timeline, outbox, counts: () => ({creates, restores})};
}

describe('durable composer continuation', () => {
  it('sends an issued active chat through Native when Workspace is unavailable', async () => {
    const value = fixture(); const saved = draft();
    await continueSend({ctx: value.ctx, client: value.client, draft: saved, projectId: null, persist: async () => undefined});
    expect(value.query).not.toHaveBeenCalled(); expect(value.command).not.toHaveBeenCalled();
    expect(value.client.refreshDirectory).not.toHaveBeenCalled(); expect(value.submit).toHaveBeenCalledTimes(1);
    expect(saved.text).toBe(''); expect(saved.continuation).toBeNull();
  });

  it('reuses provisioning identity after lost acknowledgement without another conversation', async () => {
    const value = fixture({newChat: true, loseProvisionAck: true});
    let saved = draft(false); let disk = jsonDraft(saved);
    const persist = async () => {disk = jsonDraft(saved);};
    await expect(continueSend({ctx: value.ctx, client: value.client, draft: saved, projectId: 'project', persist})).rejects.toMatchObject({code: 'command_pending'});
    saved = composerDraft(disk);
    await continueSend({ctx: value.ctx, client: value.client, draft: saved, projectId: 'project', persist});
    expect(value.counts().creates).toBe(1); expect(value.command).toHaveBeenCalledTimes(2);
    expect(value.command.mock.calls[0]?.[4]).toEqual(value.command.mock.calls[1]?.[4]);
    expect(value.outbox.size).toBe(1); expect(saved.canonical_ref).toEqual(ref);
  });

  it('restores first and replays the same frozen restore and append after a crash', async () => {
    const value = fixture({archived: true, loseAppendAck: true});
    let saved = draft(true, true); let disk = jsonDraft(saved);
    const persist = async () => {disk = jsonDraft(saved);};
    await expect(continueSend({ctx: value.ctx, client: value.client, draft: saved, projectId: null, persist})).rejects.toThrow('after durable append');
    saved = composerDraft(disk);
    await continueSend({ctx: value.ctx, client: value.client, draft: saved, projectId: null, persist});
    expect(value.counts().restores).toBe(1); expect(value.query).toHaveBeenCalledTimes(1);
    expect(value.command.mock.calls[0]?.[3]).toBe('ws7'); expect(value.command.mock.calls[1]?.[3]).toBe('ws7');
    expect(value.outbox.size).toBe(1); expect(value.submit).toHaveBeenCalledTimes(2);
    expect(value.timeline.indexOf('command')).toBeLessThan(value.timeline.indexOf('append'));
  });

  it('keeps the exact send key and model after append-before-draft-clear failure', async () => {
    const value = fixture(); let saved = draft(); let disk = jsonDraft(saved); let fail = true;
    const persist = async () => {if (saved.continuation === null && fail) {fail = false; throw new Error('draft clear failed');} disk = jsonDraft(saved);};
    await expect(continueSend({ctx: value.ctx, client: value.client, draft: saved, projectId: null, persist})).rejects.toThrow('draft clear failed');
    saved = composerDraft(disk);
    await continueSend({ctx: value.ctx, client: value.client, draft: saved, projectId: null, persist});
    expect(value.outbox.size).toBe(1); expect(value.query).not.toHaveBeenCalled();
    expect(value.submit.mock.calls.every(call => call[4].operationKey === 'send-fixed' && call[4].modelRef.model_id === 'x')).toBe(true);
  });
});

it('uses last choice only for a new draft and refuses a foreign model provider', () => {
  const state: ModelState = {provider_instance_id: 'assistant', resource_revision: 'm1', catalog_revision: 'c1', models: [], default_model_id: 'x', conversation_model_id: null, last_model_id: 'y'};
  expect(effectiveModel(state)?.model_id).toBe('x'); expect(effectiveModel(state, true)?.model_id).toBe('y');
  expect(() => modelState(state, 'other-assistant')).toThrow();
});

it('keeps confirmed pins and current route after failed persistence or unpin', async () => {
  const state = new NavigationState();
  state.setEntries([{key: 'root', title: 'Чаты', kind: 'root'}, {key: 'plugin', title: 'Плагин', kind: 'plugin'}]); state.select('plugin');
  await state.load(async () => ({version: 1, pinned_keys: ['plugin']}), async () => {throw new Error('disk full');});
  await expect(state.pin('plugin', false)).rejects.toThrow('disk full');
  expect(state.snapshot()).toMatchObject({current_key: 'plugin', pinned_keys: ['plugin']});
  await state.load(async () => ({version: 1, pinned_keys: ['plugin']}), async () => undefined);
  await state.pin('plugin', false); expect(state.snapshot()).toMatchObject({current_key: 'plugin', pinned_keys: []});
  expect(() => state.require('foreign')).toThrow();
});

it('accepts explicit navigation surface selectors and refuses them on other roles', () => {
  const profile = {version: 1, client_instances: [], windows: [], roles: [{role: 'settings', providers: [], surfaces: ['settings']}], selections: []};
  expect(parseClientProfile(profile).roles[0]?.surfaces).toEqual(['settings']);
  expect(() => parseClientProfile({...profile, roles: [{role: 'sidebar', providers: [], surfaces: ['settings']}]})).toThrow();
  expect(() => parseClientProfile({...profile, roles: [{role: 'settings', providers: [], surfaces: ['settings', 'settings']}]})).toThrow();
});

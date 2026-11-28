import {expect, it} from 'vitest';
import type {JsonObject} from '@serafima/ui-sdk';
import {readScopedDraft} from '../../../plugins/assistant/frontend/src/drafts';

it('does not resurrect a legacy unscoped value after the canonical draft is deleted', async () => {
  const owner = {source: 'client', instance_id: 'assistant_a'};
  const current: JsonObject = {owner, surface: {owner: {source: 'client', instance_id: 'workspace_a'}, kind: 'surface', local_id: 'workspace'}, context_contract: 'assistant.conversation.v1', scope_key: 'assistant:a'};
  const legacy: JsonObject = {owner, surface: {owner, kind: 'surface', local_id: 'assistant_panel'}, context_contract: 'ui.empty.v1', scope_key: 'assistant:a'};
  const key = (value: JsonObject) => JSON.stringify(value);
  const values = new Map<string, unknown>([[key(current), {text: 'current'}], [key(legacy), {text: 'old'}]]);
  const writes: JsonObject[] = [];
  const drafts = {read: async (location: JsonObject) => values.get(key(location)) ?? null, save: async (location: JsonObject, value: unknown) => {writes.push(location); values.set(key(location), value);}};
  expect(await readScopedDraft(drafts, current, 'a', 'a', () => true)).toEqual({text: 'current'});
  values.delete(key(current));
  expect(await readScopedDraft(drafts, current, 'a', 'a', () => true)).toBeNull();
  expect(writes).toEqual([]);
  expect(values.get(key(legacy))).toEqual({text: 'old'});
});

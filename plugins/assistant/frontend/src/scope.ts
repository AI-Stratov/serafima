import {UiSdkError, type JsonValue} from '@serafima/ui-sdk';
import type {TextSnapshot} from './text';

import type {ConversationContext, ConversationViewContext, DraftContext} from '@serafima/conversation-ui-contracts';

export function conversationContext(value: unknown): ConversationContext {
  if (value === null || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 1 || !Object.hasOwn(value, 'conversation_ref')) throw new UiSdkError('bad_slot_context', 'conversation context must carry an issued reference');
  const ref = (value as Record<string, unknown>)['conversation_ref'];
  if (ref === null || typeof ref !== 'object' || Array.isArray(ref) || Object.keys(ref).length !== 2) throw new UiSdkError('bad_slot_context', 'invalid conversation reference');
  const row = ref as Record<string, unknown>;
  if (typeof row['provider_instance_id'] !== 'string' || !row['provider_instance_id'].trim() || typeof row['conversation_id'] !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(row['conversation_id'])) throw new UiSdkError('bad_slot_context', 'invalid conversation reference');
  return {conversation_ref: {provider_instance_id: row['provider_instance_id'], conversation_id: row['conversation_id']}};
}

export function conversationCodec(value: unknown): JsonValue {
  const parsed = conversationContext(value);
  return {conversation_ref: {provider_instance_id: parsed.conversation_ref.provider_instance_id, conversation_id: parsed.conversation_ref.conversation_id}};
}

export function scopedConversationAvailable(context: ConversationContext, snapshot: TextSnapshot & {directory_refresh_supported?: boolean; conversation_provider_instance_id?: string | null}): boolean {
  const directory = snapshot.connected ? (snapshot.directory_refresh_supported === true ? snapshot.hello : null) : snapshot.remembered_directory;
  return snapshot.conversation_provider_instance_id === context.conversation_ref.provider_instance_id && directory?.conversations.some(item => item.conversation_id === context.conversation_ref.conversation_id) === true;
}

export function draftContext(value: unknown): DraftContext {
  if (value === null || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 2) throw new UiSdkError('bad_slot_context', 'draft context must carry a local draft identity');
  const row = value as Record<string, unknown>;
  if (typeof row['draft_id'] !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,127}$/.test(row['draft_id']) || row['project_id'] !== null && (typeof row['project_id'] !== 'string' || !row['project_id'] || row['project_id'].length > 128)) throw new UiSdkError('bad_slot_context', 'invalid local draft identity');
  return {draft_id: row['draft_id'], project_id: row['project_id'] as string | null};
}

export function draftCodec(value: unknown): JsonValue {return {...draftContext(value)};}

export function conversationViewContext(value: unknown): ConversationViewContext {
  if (value === null || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 2 || typeof (value as Record<string, unknown>)['archived'] !== 'boolean') throw new UiSdkError('bad_slot_context', 'conversation view must carry confirmed archive metadata');
  const row = value as Record<string, unknown>;
  return {...conversationContext({conversation_ref: row['conversation_ref']}), archived: row['archived'] as boolean};
}
export function conversationViewCodec(value: unknown): JsonValue {
  const view = conversationViewContext(value);
  return {conversation_ref: {...view.conversation_ref}, archived: view.archived};
}

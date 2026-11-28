import {UiSdkError, type JsonObject} from '@serafima/ui-sdk';
import {draftScopeKey} from './panel';
import type {AssistantDrafts} from './text';

export async function readScopedDraft(drafts: AssistantDrafts, currentKey: JsonObject, conversationId: string, _defaultConversationId: string | null, authorized: () => boolean): Promise<unknown> {
  const check = (): void => {if (!authorized()) throw new UiSdkError('scope_unavailable', 'conversation scope is not verified');};
  check();
  const owner = currentKey['owner'];
  if (owner === null || typeof owner !== 'object' || Array.isArray(owner) || currentKey['context_contract'] !== 'assistant.conversation.v1' || currentKey['scope_key'] !== draftScopeKey(conversationId)) throw new UiSdkError('bad_draft_scope', 'invalid conversation draft location');
  const current = await drafts.read(currentKey);
  check();
  return current;
}

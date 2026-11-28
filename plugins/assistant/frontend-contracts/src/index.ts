
import type {JsonObject} from '@serafima/ui-sdk';

export const COMPOSER_ACTIONS_CONTEXT = 'conversation.composer.actions.v1';
export const ENTRY_AFTER_CONTEXT = 'conversation.entry.after.v1';
export const SIDEBAR_CONTEXT = 'layout.sidebar.v1';

export interface ComposerAction {
  readonly action_id: string;
  readonly title: string;
  readonly input: JsonObject;
}

export interface ComposerActionsContext {
  readonly actions: readonly ComposerAction[];
}

export interface EntryAfterContext {
  readonly message_id: string;
}

export interface SidebarContext {
  readonly title: string;
}

export const CONVERSATION_CONTEXT = 'assistant.conversation.v1';

export interface ConversationContext {
  readonly conversation_ref: {readonly provider_instance_id: string; readonly conversation_id: string};
}

export const CONVERSATION_VIEW_CONTEXT = 'assistant.conversation.view.v1';
export interface ConversationViewContext extends ConversationContext {readonly archived: boolean}

export const DRAFT_CONTEXT = 'assistant.draft.v1';
export interface DraftContext {
  readonly draft_id: string;
  readonly project_id: string | null;
}

export const CONVERSATION_PROMOTED_EVENT = 'serafima:conversation-promoted';
export const DRAFT_STATUS_EVENT = 'serafima:draft-status';
export interface ConversationPromotion {
  readonly draft_id: string;
  readonly project_id: string | null;
  readonly conversation_ref: ConversationContext['conversation_ref'];
  acknowledge(): Promise<void>;
}

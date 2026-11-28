
import {defineUiModule} from '@serafima/ui-sdk';
import AssistantPanel from './AssistantPanel.vue';
import {conversationCodec, conversationViewCodec, draftCodec} from './scope';

export {activeTurnOf, draftScopeKey, mergeTurns, outboxActions, queuedTurnOf, receiptTurnId, shouldSend} from './panel';
export {nativeTextClient} from './text';
export {conversationCodec, conversationContext, scopedConversationAvailable} from './scope';
export type {AssistantTextClient, TextEntry, TextHello, TextOutboxCommand, TextSnapshot, TextTrigger} from './text';

const EMPTY = 'ui.empty.v1';
const CONVERSATION = 'assistant.conversation.v1';
const DRAFT = 'assistant.draft.v1';
const VIEW = 'assistant.conversation.view.v1';

export default defineUiModule({
  ui_api: '1',
  module_id: 'assistant-ui',
  components: {
    AssistantPanel: {component: AssistantPanel as never, props_contract: EMPTY, slot_ids: []},
    ScopedAssistantPanel: {component: AssistantPanel as never, props_contract: CONVERSATION, slot_ids: []},
    DraftAssistantPanel: {component: AssistantPanel as never, props_contract: DRAFT, slot_ids: []},
    ConversationViewPanel: {component: AssistantPanel as never, props_contract: VIEW, slot_ids: []},
  },
  slots: {},
  contexts: {[CONVERSATION]: conversationCodec, [DRAFT]: draftCodec, [VIEW]: conversationViewCodec},
  context_requires: {},
  client_declarations: [
    {
      kind: 'ui.placement',
      local_id: 'workspace_conversation_view',
      payload: {
        target: {role: 'workspace-conversation', slot_id: 'conversation_view', contract: 'workspace.conversation.view.slot.v1', context_contract: VIEW},
        order: 0,
        content: {type: 'component', module_id: 'assistant-ui', export_id: 'ConversationViewPanel', props_contract: VIEW, fallback: null},
        help_ref: null,
      },
    },
    {
      kind: 'ui.placement',
      local_id: 'workspace_draft',
      payload: {
        target: {role: 'workspace-conversation', slot_id: 'draft', contract: 'workspace.draft.slot.v1', context_contract: DRAFT},
        order: 0,
        content: {type: 'component', module_id: 'assistant-ui', export_id: 'DraftAssistantPanel', props_contract: DRAFT, fallback: null},
        help_ref: null,
      },
    },
    {
      kind: 'ui.placement',
      local_id: 'workspace_conversation',
      payload: {
        target: {role: 'workspace-conversation', slot_id: 'conversation', contract: 'workspace.conversation.slot.v1', context_contract: CONVERSATION},
        order: 0,
        content: {type: 'component', module_id: 'assistant-ui', export_id: 'ScopedAssistantPanel', props_contract: CONVERSATION, fallback: null},
        help_ref: null,
      },
    },
    {
      kind: 'ui.surface',
      local_id: 'assistant_panel',
      payload: {
        title: 'Ассистент',
        context_contract: EMPTY,
        presentation: 'route',
        content: {type: 'component', module_id: 'assistant-ui', export_id: 'AssistantPanel', props_contract: EMPTY, fallback: null},
        help_ref: null,
      },
    },
  ],
  createInstance: ctx => Promise.resolve({state: {bindings: ctx.bindings, config: ctx.config}, dispose: () => Promise.resolve()}),
});

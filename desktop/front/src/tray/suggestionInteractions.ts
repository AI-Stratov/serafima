import {reactive} from 'vue';
import type {TrayFeedbackVerdict} from './types';

export type SaveSuggestionFeedback = (id: string, verdict: TrayFeedbackVerdict, note?: string) => Promise<boolean>;

interface CardInteraction {
  editor: 'comment' | 'feedback' | null;
  comment: string;
  note: string;
  useful: boolean;
  collapsed: boolean;
  savingFeedback: boolean;
  previewBusy: boolean;
}

export function createSuggestionInteractions() {
  const byId = reactive(new Map<string, CardInteraction>());

  function forCard(id: string): CardInteraction {
    const existing = byId.get(id);
    if (existing) return existing;
    const edit = reactive<CardInteraction>({
      editor: null, comment: '', note: '', useful: false, collapsed: false,
      savingFeedback: false, previewBusy: false,
    });
    byId.set(id, edit);
    return edit;
  }

  async function markUseful(id: string, save?: SaveSuggestionFeedback): Promise<void> {
    if (!save) return;
    const edit = forCard(id);
    if (edit.savingFeedback || edit.useful) return;
    edit.savingFeedback = true;
    try {
      if (await save(id, 'useful')) edit.useful = true;
    } finally {
      edit.savingFeedback = false;
    }
  }

  function cancelEditor(id: string): void {
    const edit = byId.get(id);
    if (!edit) return;
    if (edit.editor === 'comment') edit.comment = '';
    if (edit.editor === 'feedback') edit.note = '';
    edit.editor = null;
  }

  return {byId, forCard, markUseful, cancelEditor};
}

export type SuggestionInteractions = ReturnType<typeof createSuggestionInteractions>;

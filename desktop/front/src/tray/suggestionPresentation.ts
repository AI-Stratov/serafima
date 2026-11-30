import type {SuggestionCard} from './types';

export const POPOVER_CARD_LIMIT = 3;

const OPEN_LABELS: Readonly<Record<string, string>> = {
  telegram: 'Открыть в Telegram',
  sentry: 'Открыть инцидент',
  caldav: 'Открыть событие',
};

function webLink(url?: string): url is string {
  if (!url || !/^https?:\/\//i.test(url) || /\s/u.test(url)) return false;
  try {
    return Boolean(new URL(url).hostname);
  } catch {
    return false;
  }
}

export function suggestionLink(card: SuggestionCard): {url: string; label: string} | null {
  const action = card.actions?.find(item => item.kind === 'open_url' && webLink(item.url));
  const url = action?.url || card.evidence_links?.find(item => webLink(item.url))?.url;
  if (!url) return null;
  const label = card.source_kind === 'caldav' && action?.label
    ? action.label
    : OPEN_LABELS[card.source_kind] ?? action?.label ?? 'Открыть';
  return {url, label};
}

export function suggestionContent(card: SuggestionCard) {
  let {title, summary} = card;
  let context = card.project_key || '';
  let reason = card.why_now;
  let participants = '';
  let participantLabel = '';
  let startsAt: number | null = null;

  if (card.source_kind === 'telegram') {
    const from = /^Telegram \[(.+)\]: (.+)$/u.exec(title);
    if (from) {
      context = from[1] ?? context;
      title = reason;
      reason = from[2] ?? '';
    }
  }
  if (card.source_kind === 'caldav') {
    const [firstLine, ...description] = summary.split('\n');
    if (firstLine?.startsWith('Участники:')) {
      participants = firstLine.slice('Участники:'.length).trim();
      const names = participants.split(',').map(name => name.trim()).filter(Boolean);
      participantLabel = names.length > 2 ? `${names[0]} и ещё ${names.length - 1}` : participants;
      summary = description.join('\n').trim();
    }
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}.*(?:Z|[+-]\d{2}:\d{2})$/u.test(reason)) {
      const timestamp = Date.parse(reason);
      if (Number.isFinite(timestamp)) startsAt = timestamp;
    }
  }
  return {title, summary, context, reason, participants, participantLabel, startsAt};
}

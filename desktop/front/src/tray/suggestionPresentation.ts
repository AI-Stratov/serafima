import type {TrayIconName} from './TrayIcon.vue';
import {formatSourceLabel} from './presence';
import type {ActionGateDraft, SuggestionCard} from './types';

export const POPOVER_CARD_LIMIT = 3;
const GROUP_PREVIEW_LIMIT = 5;

export type PopoverFeedRow =
  | {kind: 'single'; key: string; card: SuggestionCard}
  | {kind: 'cluster'; key: string; cards: SuggestionCard[]; total: number};

const SOURCE_ICON_MAP: Readonly<Record<string, TrayIconName>> = {
  gitlab: 'gitlab',
  jira: 'jira',
  calendar: 'calendar',
  caldav: 'calendar',
  sentry: 'sentry',
  telegram: 'telegram',
  confluence: 'confluence',
  mail: 'mail',
};

export function sourceIconName(sourceKind: string): TrayIconName {
  return Object.hasOwn(SOURCE_ICON_MAP, sourceKind) ? SOURCE_ICON_MAP[sourceKind]! : 'ask';
}

export function draftDestination(draft: ActionGateDraft): string {
  const source = formatSourceLabel(draft.source_kind);
  const target = draft.target_label || draft.target;
  return target === source || target.startsWith(source + ' ') ? target : `${source} ${target}`;
}

const plurals = new Intl.PluralRules('ru');
function counted(count: number, forms: readonly [string, string, string]): string {
  const plural = plurals.select(count);
  return count + ' ' + forms[plural === 'one' ? 0 : plural === 'few' ? 1 : 2];
}

export function formatGroupCount(source: string, count: number): string {
  return counted(count, source === 'jira' ? ['задача', 'задачи', 'задач'] : ['сигнал', 'сигнала', 'сигналов']);
}

export function formatCardCount(count: number): string {
  return counted(count, ['карточка', 'карточки', 'карточек']);
}

export function formatRelativeAge(iso?: string | null, nowMs = Date.now()): string {
  if (!iso) return '';
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return '';
  const diffMin = Math.max(0, Math.round((nowMs - ts) / 60_000));
  if (diffMin < 1) return 'сейчас';
  if (diffMin < 60) return `${diffMin} мин`;
  const diffHours = Math.round(diffMin / 60);
  if (diffHours < 48) return `${diffHours} ч`;
  const diffDays = Math.round(diffHours / 24);
  return `${diffDays} дн.`;
}

export function splitCardRefAndTitle(title: string): {refCode: string; rest: string} {
  const match = /^([A-ZА-ЯЁ]+-\d+|!\d+|#\d+)(?::\s*|\s+)(.+)$/u.exec(title.trim());
  if (!match) {
    return {refCode: '', rest: title};
  }
  return {refCode: match[1] ?? '', rest: match[2] ?? title};
}

export function groupSuggestionsForPopover(
  cards: readonly SuggestionCard[],
  limit = POPOVER_CARD_LIMIT,
): PopoverFeedRow[] {
  const buckets = new Map<string, SuggestionCard[]>();
  const order: string[] = [];

  for (const card of cards) {
    const content = suggestionContent(card);
    const reasonKey = content.reason.trim().toLowerCase();
    const key = reasonKey ? `${card.source_kind}::${reasonKey}` : `card::${card.suggestion_id}`;
    const bucket = buckets.get(key);
    if (bucket) {
      bucket.push(card);
    } else {
      buckets.set(key, [card]);
      order.push(key);
    }
  }

  const rows: PopoverFeedRow[] = [];
  for (const key of order) {
    if (rows.length >= limit) break;
    const items = buckets.get(key) ?? [];
    if (items.length > 1) {
      rows.push({kind: 'cluster', key, cards: items.slice(0, GROUP_PREVIEW_LIMIT), total: items.length});
    } else if (items[0]) {
      rows.push({kind: 'single', key: items[0].suggestion_id, card: items[0]});
    }
  }
  return rows;
}

const OPEN_LABELS: Readonly<Record<string, string>> = {
  telegram: 'Открыть в Telegram',
  sentry: 'Открыть инцидент',
  calendar: 'Открыть календарь',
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

  if (card.source_kind === 'gitlab' && context && title.startsWith(context + ' ')) {
    const withoutProject = title.slice(context.length + 1);
    if (/^!\d+(?=[:\s])/.test(withoutProject)) title = withoutProject;
  }
  if (card.source_kind === 'telegram') {
    const from = /^Telegram \[(.+)\]: (.+)$/u.exec(title);
    if (from) {
      context = from[1] ?? context;
      title = reason;
      reason = from[2] ?? '';
    }
  }
  if (card.meeting) {
    const names = card.meeting.attendees;
    participants = names.join(', ');
    participantLabel = names.length > 2 ? `${names[0]} и ещё ${names.length - 1}` : participants;
    const timestamp = Date.parse(card.meeting.starts_at);
    if (Number.isFinite(timestamp)) startsAt = timestamp;
  } else if (card.source_kind === 'caldav') {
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

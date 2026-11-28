import type {ActiveTask, SuggestionCard, ThemePreference, TrayPresence} from './types';

export interface PresenceSnapshot {
  readonly connected: boolean;
  readonly presence: TrayPresence;
  readonly activeTurnId?: string | null;
  readonly activeTasks?: readonly ActiveTask[];
  readonly quietUntil?: string | null;
  readonly cards: readonly SuggestionCard[];
}

const SOURCE_LABELS: Readonly<Record<string, string>> = {
  jira: 'Jira',
  gitlab: 'GitLab',
  confluence: 'Confluence',
  voice: 'Голос',
  voice_bridge: 'Голос',
};

export function formatSourceLabel(sourceKind: string): string {
  return SOURCE_LABELS[sourceKind] ?? sourceKind;
}

export function presenceFromFeedState(
  presenceState: string | undefined,
  connected: boolean,
  hasActiveTurn = false,
): TrayPresence {
  if (hasActiveTurn) {
    return 'thinking';
  }
  if (presenceState === 'degraded') {
    return 'degraded';
  }
  if (presenceState === 'attention') {
    return 'attention';
  }
  if (presenceState === 'working' || presenceState === 'thinking') {
    return 'thinking';
  }
  return connected ? 'idle' : 'offline';
}

export function presenceLabel(state: PresenceSnapshot): string {
  if (!state.connected || state.presence === 'offline') {
    return 'Нет связи с сервером';
  }
  if (state.presence === 'degraded') {
    return 'Есть сбой источника';
  }
  if (state.presence === 'thinking' || (state.activeTurnId ?? null) !== null) {
    return 'Разбираю вопрос';
  }
  if (state.activeTasks && state.activeTasks.length > 0) {
    return state.activeTasks[0]?.label ?? 'Проверяю события';
  }
  if (state.quietUntil) {
    return 'Тихий режим';
  }
  if (state.presence === 'attention' && state.cards.length > 0) {
    return `Важно: ${state.cards.length}`;
  }
  return 'На связи, срочного нет';
}

export function widgetStatusLabel(state: {
  readonly connected: boolean;
  readonly presence: TrayPresence;
  readonly quietUntil: string | null;
  readonly cardCount: number;
}): string {
  if (!state.connected || state.presence === 'offline') {
    return 'Нет связи с сервером';
  }
  if (state.presence === 'degraded') {
    return 'Есть сбой источника';
  }
  if (state.quietUntil) {
    return 'Тихий режим';
  }
  if (state.cardCount > 0) {
    return `Открыто: ${state.cardCount}`;
  }
  return 'Всё спокойно';
}

export function applyDocumentTheme(theme: ThemePreference): void {
  if (typeof document === 'undefined') {
    return;
  }
  if (theme === 'light' || theme === 'dark') {
    document.documentElement.setAttribute('data-theme', theme);
    return;
  }
  const dark =
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-color-scheme: dark)').matches;
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
}

export function bindSystemThemeWatcher(getTheme: () => ThemePreference): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return () => {};
  }
  const mq = window.matchMedia('(prefers-color-scheme: dark)');
  const onChange = (): void => {
    if (getTheme() === 'auto') {
      applyDocumentTheme('auto');
    }
  };
  if (typeof mq.addEventListener === 'function') {
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }
  return () => {};
}

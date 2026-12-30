import sourceLabels from './sourceLabels.json';
import {applyDocumentThemeConfig, type TrayAppearance} from './themes';
import type {ActiveTask, SuggestionCard, ThemeCatalogResponse, ThemePreference, TrayPresence} from './types';

export interface PresenceSnapshot {
  readonly connected: boolean;
  readonly presence: TrayPresence;
  readonly activeTurnId?: string | null;
  readonly activeTasks?: readonly ActiveTask[];
  readonly quietUntil?: string | null;
  readonly cards: readonly SuggestionCard[];
}

const SOURCE_LABELS: ReadonlyMap<string, string> = new Map(Object.entries(sourceLabels));

export function formatSourceLabel(sourceKind: string): string {
  return SOURCE_LABELS.get(sourceKind) ?? sourceKind;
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

export type VoicePhase = 'idle' | 'recording' | 'transcribing';
export type OrbState = 'idle' | 'listening' | 'working' | 'attention' | 'degraded' | 'offline';

export function orbPresentation(state: PresenceSnapshot, voice: VoicePhase): {state: OrbState; label: string} {
  if (voice === 'recording') return {state: 'listening', label: 'Слушаю'};
  if (!state.connected || state.presence === 'offline') return {state: 'offline', label: 'Нет связи с сервером'};
  if (state.presence === 'degraded') return {state: 'degraded', label: 'Есть сбой источника'};
  if (voice === 'transcribing') return {state: 'working', label: 'Распознаю речь'};
  if (state.presence === 'thinking' || state.activeTurnId || state.activeTasks?.length) {
    return {state: 'working', label: 'Разбираю вопрос'};
  }
  if (state.quietUntil) return {state: 'idle', label: 'Тихий режим'};
  if (state.presence === 'attention') return {state: 'attention', label: 'Есть важное'};
  return {state: 'idle', label: 'На связи'};
}

export function applyDocumentTheme(
  theme: ThemePreference | TrayAppearance,
  catalog: ThemeCatalogResponse | null = null,
): void {
  applyDocumentThemeConfig(theme, catalog);
}

export function bindSystemThemeWatcher(
  getTheme: () => ThemePreference | TrayAppearance,
  getCatalog: () => ThemeCatalogResponse | null = () => null,
): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return () => {};
  }
  const mq = window.matchMedia('(prefers-color-scheme: dark)');
  const onChange = (): void => {
    const current = getTheme();
    const pref = typeof current === 'string' ? current : current.theme;
    if (pref === 'auto') {
      applyDocumentThemeConfig(current, getCatalog());
    }
  };
  if (typeof mq.addEventListener === 'function') {
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }
  return () => {};
}

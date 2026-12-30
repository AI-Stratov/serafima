// Разделы настроек для вкладок и навигации из приложения.
import type {TrayIconName} from './TrayIcon.vue';

export const settingsSections = [
  {key: 'general', label: 'Общее', icon: 'settings'},
  {key: 'sources', label: 'Подключения', icon: 'stack'},
  {key: 'rules', label: 'Правила', icon: 'adjust'},
  {key: 'voice', label: 'Голос и хоткеи', icon: 'mic'},
  {key: 'memory', label: 'Память', icon: 'memory'},
] as const satisfies ReadonlyArray<{key: string; label: string; icon: TrayIconName}>;

export type SettingsTab = (typeof settingsSections)[number]['key'];

export function isSettingsTab(value: unknown): value is SettingsTab {
  return settingsSections.some(section => section.key === value);
}

import {UiSdkError, type JsonValue, type UiNavigationEntry, type UiNavigationSnapshot} from '@serafima/ui-sdk';

export class NavigationState {
  private entries: readonly UiNavigationEntry[] = [];
  private current: string | null = null;
  private pins: readonly string[] = [];
  private ready = false;
  private listeners = new Set<() => void>();
  private writes = Promise.resolve();
  private save: ((value: JsonValue) => Promise<void>) | null = null;

  snapshot = (): UiNavigationSnapshot => ({entries: this.entries.map(entry => ({...entry})), current_key: this.current, pinned_keys: this.pins.filter(key => this.entries.some(entry => entry.key === key && entry.kind === 'plugin')), ready: this.ready});
  subscribe = (handler: () => void): (() => void) => {this.listeners.add(handler); return () => {this.listeners.delete(handler);};};
  private publish(): void {for (const listener of this.listeners) listener();}

  setEntries(entries: readonly UiNavigationEntry[]): void {
    if (new Set(entries.map(entry => entry.key)).size !== entries.length) throw new UiSdkError('bad_navigation', 'navigation entries conflict');
    this.entries = entries.map(entry => ({...entry}));
    this.publish();
  }

  select(key: string): void {this.current = key; this.publish();}
  require(key: string): UiNavigationEntry {
    const entry = this.entries.find(entry => entry.key === key);
    if (!entry) throw new UiSdkError('unknown_surface', 'Раздел больше недоступен. Вернитесь к чатам.');
    return entry;
  }

  async load(read: () => Promise<JsonValue | null>, save: (value: JsonValue) => Promise<void>): Promise<void> {
    this.ready = false;
    this.save = save;
    try {
      const value = await read();
      if (value === null) this.pins = this.entries.filter(entry => entry.kind === 'plugin').slice(0, 4).map(entry => entry.key);
      else {
        if (typeof value !== 'object' || Array.isArray(value)) throw new UiSdkError('bad_preferences', 'Закрепления сохранены в неподдерживаемом формате.');
        const row = value as Record<string, JsonValue>;
        if (row['version'] !== 1 || !Array.isArray(row['pinned_keys']) || Object.keys(row).some(key => !['version', 'pinned_keys'].includes(key))) throw new UiSdkError('bad_preferences', 'Закрепления сохранены в неподдерживаемом формате.');
        const keys = row['pinned_keys'];
        if (keys.length > 256 || keys.some(key => typeof key !== 'string' || !key || key.length > 2048) || new Set(keys).size !== keys.length) throw new UiSdkError('bad_preferences', 'Закрепления повреждены.');
        this.pins = [...keys] as string[];
      }
      this.ready = true;
    } finally {this.publish();}
  }

  pin = (key: string, pinned: boolean): Promise<void> => {
    const write = this.writes.catch(() => undefined).then(async () => {
      if (!this.ready || !this.save) throw new UiSdkError('preferences_unavailable', 'Закрепления пока недоступны. Обновите подключение.');
      if (this.require(key).kind !== 'plugin') throw new UiSdkError('bad_navigation', 'Этот раздел закреплять не нужно.');
      const candidate = pinned ? [...new Set([...this.pins, key])] : this.pins.filter(value => value !== key);
      await this.save({version: 1, pinned_keys: candidate});
      this.pins = candidate;
      this.publish();
    });
    this.writes = write;
    return write;
  };
}

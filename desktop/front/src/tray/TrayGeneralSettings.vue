<script setup lang="ts">
import {computed, nextTick, reactive, ref, watch} from 'vue';
import {resolvePalette, resolveSurface} from './themes';
import AppearancePicker from './appearance/AppearancePicker.vue';
import WidgetSizePicker from './WidgetSizePicker.vue';
import type {
  DiagnosticEntry,
  HotkeyState,
  ThemeCatalogResponse,
  ThemeSurface,
  TrayPrefs,
  TrayTransport,
} from './types';

const HOTKEY_PRESETS = [
  {label: 'Option+Space', value: 'Alt+Space'},
  {label: 'Cmd+Shift+V', value: 'CommandOrControl+Shift+V'},
  {label: 'Cmd+Shift+K', value: 'CommandOrControl+Shift+K'},
];

const HOST_OS_LABELS: Readonly<Record<string, string>> = {
  macos: 'macOS',
  windows: 'Windows',
  linux: 'Linux',
};

const props = withDefaults(defineProps<{
  section?: 'general' | 'voice';
  prefs: TrayPrefs;
  themeCatalog?: ThemeCatalogResponse | null;
  refreshThemes?: () => Promise<void>;
  importTheme?: (rawJson: string) => Promise<boolean>;
  deleteTheme?: (themeId: string) => Promise<boolean>;
  openThemesDir?: () => Promise<void>;
  hotkey: HotkeyState;
  autostartEnabled: boolean;
  quietUntil: string | null;
  savePrefs: (prefs: Parameters<TrayTransport['savePrefs']>[0]) => Promise<boolean>;
  micDevices?: string[];
  appVersion?: string;
  diagnostics?: DiagnosticEntry[];
  serverId?: string;
  connected?: boolean;
}>(), {section: 'general'});

const emit = defineEmits<{
  setQuiet: [minutes: number | null];
  clearDiagnostics: [];
}>();

const savedForm = computed(() => ({
  hotkey: props.prefs.hotkey,
  sound_enabled: props.prefs.sound_enabled,
  autostart: props.autostartEnabled,
  theme: props.prefs.theme,
  theme_surface: (props.prefs.theme_surface ?? 'auto') as ThemeSurface,
  theme_material: props.prefs.theme_material ?? 'glass',
  theme_palette: props.themeCatalog
    ? resolvePalette(props.prefs.theme_palette, 'auto', props.themeCatalog)
    : props.prefs.theme_palette ?? 'default',
  widget_enabled: Boolean(props.prefs.widget_enabled),
  widget_size: props.prefs.widget_size ?? 'card',
  mic_device: props.prefs.mic_device ?? '',
}));
const form = reactive({...savedForm.value});
const formKeys = Object.keys(form) as (keyof typeof form)[];
const manualKeys = computed(() => props.section === 'voice' ? ['hotkey', 'mic_device'] as const : ['sound_enabled', 'autostart'] as const);
const dirty = computed(() => manualKeys.value.some(key => form[key] !== savedForm.value[key]));
const saving = ref(false);
const themeBusy = ref(false);
const prefsBusy = computed(() => saving.value || themeBusy.value);
const themeFileInput = ref<HTMLInputElement | null>(null);
const diagnosticsButton = ref<HTMLButtonElement>();

const diagnosticsOpen = ref(false);
const hostOsLabel = computed(() => {
  const os = props.themeCatalog?.host_os ?? 'macos';
  return HOST_OS_LABELS[os] ?? os;
});
const customThemes = computed(() => props.themeCatalog?.custom_themes ?? []);
const showsMacMaterial = computed(() => resolveSurface(form.theme_surface, props.themeCatalog ?? null) === 'macos');
const omarchy = computed(() => props.themeCatalog?.omarchy ?? null);
const displayedPalette = computed(() => resolvePalette(form.theme_palette, form.theme, props.themeCatalog ?? null));
const paletteHint = computed(() => {
  if (form.theme_palette === 'omarchy-live' && omarchy.value?.detected && displayedPalette.value === 'default') {
    return omarchy.value.appearance === 'dark'
      ? 'Omarchy передаёт тёмную палитру. В светлом режиме используются базовые цвета.'
      : 'Omarchy передаёт светлую палитру. В тёмном режиме используются базовые цвета.';
  }
  const saved = props.prefs.theme_palette;
  if (props.themeCatalog && saved && saved !== 'default' && savedForm.value.theme_palette === 'default' && form.theme_palette === 'default') {
    return saved === 'omarchy-live'
      ? 'Палитра Omarchy недоступна. Сейчас используются базовые цвета.'
      : 'Сохранённая палитра недоступна. Сейчас используются базовые цвета.';
  }
  return '';
});

const palettes = computed(() => [
  {key: 'default', name: 'Стандартная', swatches: ['#f6f5f2', '#615f59', '#242429', '#b6b5c4']},
  ...(omarchy.value?.detected ? [{
    key: 'omarchy-live', name: omarchy.value.theme_name || 'Omarchy', swatches: omarchy.value.preview_swatches,
  }] : []),
  ...customThemes.value.map(pack => ({key: 'custom:' + pack.id, name: pack.name, swatches: pack.preview_swatches})),
]);

function mergePristine(previous: typeof form, current: typeof form): void {
  for (const key of formKeys) {
    if (form[key] === previous[key]) Object.assign(form, {[key]: current[key]});
  }
}

watch([savedForm, () => props.themeCatalog], ([next, catalog], [previous]) => {
  mergePristine(previous, next);
  if (catalog && resolvePalette(form.theme_palette, 'auto', catalog) !== form.theme_palette) {
    form.theme_palette = next.theme_palette;
  }
});

async function submitGeneral(): Promise<void> {
  if (prefsBusy.value || !dirty.value) return;
  const submitted = {...savedForm.value};
  const changes: Parameters<TrayTransport['savePrefs']>[0] = {};
  for (const key of manualKeys.value) {
    if (form[key] === submitted[key]) continue;
    Object.assign(submitted, {[key]: form[key]});
    Object.assign(changes, {[key]: key === 'mic_device' ? form.mic_device.trim() || null : form[key]});
  }
  saving.value = true;
  try {
    if (await props.savePrefs(changes)) {
      await nextTick();
      mergePristine(submitted, savedForm.value);
    }
  } finally {
    saving.value = false;
  }
}

async function changeAppearance<K extends 'theme' | 'theme_material' | 'theme_surface' | 'theme_palette' | 'widget_size' | 'widget_enabled'>(key: K, value: typeof form[K]): Promise<void> {
  if (prefsBusy.value || value === savedForm.value[key]) return;
  saving.value = true;
  try {
    Object.assign(form, {[key]: value});
    const ok = await props.savePrefs({[key]: value});
    if (!ok) Object.assign(form, {[key]: savedForm.value[key]});
  } finally {
    saving.value = false;
  }
}

function triggerThemeImport(): void {
  themeFileInput.value?.click();
}

async function onThemeFilePicked(event: Event): Promise<void> {
  const input = event.currentTarget as HTMLInputElement;
  const file = input.files?.[0];
  input.value = '';
  if (!file || !props.importTheme || prefsBusy.value) return;
  themeBusy.value = true;
  try {
    const raw = await file.text();
    if (await props.importTheme(raw)) {
      await nextTick();
      form.theme_palette = savedForm.value.theme_palette;
    }
  } finally {
    themeBusy.value = false;
  }
}

async function onRefreshThemes(): Promise<void> {
  if (!props.refreshThemes || prefsBusy.value) return;
  themeBusy.value = true;
  try {
    await props.refreshThemes();
  } finally {
    themeBusy.value = false;
  }
}

async function onDeleteTheme(themeId: string): Promise<void> {
  if (!props.deleteTheme || prefsBusy.value) return;
  themeBusy.value = true;
  try {
    await props.deleteTheme(themeId);
  } finally {
    themeBusy.value = false;
  }
}

function closeDiagnostics(): void {
  diagnosticsOpen.value = false;
  diagnosticsButton.value?.focus();
}

</script>

<template>
  <div v-if="section === 'voice' && hotkey.conflict" class="tray-banner tray-banner--error">
    {{ hotkey.conflict }}
  </div>

  <form class="general-preferences" @submit.prevent="submitGeneral">
    <fieldset v-if="section === 'general'" class="preference-section" :disabled="prefsBusy">
      <legend>Оформление</legend>
      <AppearancePicker :model-value="form.theme" @update:model-value="value => changeAppearance('theme', value)" />
      <div class="palette-group">
        <div class="palette-top">
          <h3 id="color-palette">Цветовая палитра</h3>
          <button v-if="importTheme" type="button" class="palette-link" @click="triggerThemeImport">Импортировать…</button>
        </div>
        <div class="palette-options" role="radiogroup" aria-labelledby="color-palette">
          <label v-for="item in palettes" :key="item.key" class="palette-choice">
            <input type="radio" name="tray-palette" :value="item.key" :checked="form.theme_palette === item.key"
              @change="changeAppearance('theme_palette', item.key)">
            <span class="palette-label">{{ item.name }}</span>
            <span v-if="form.theme_palette === item.key" class="palette-check" aria-hidden="true">✓</span>
            <span class="tray-theme-swatches" aria-hidden="true">
              <span v-for="(color, index) in item.swatches" :key="index" class="tray-swatch" :style="{backgroundColor: color}" />
            </span>
          </label>
        </div>
        <p v-if="paletteHint" id="palette-hint" class="tray-card-meta" role="status">{{ paletteHint }}</p>
        <input ref="themeFileInput" type="file" accept=".json,application/json" class="tray-file-input-hidden" @change="onThemeFilePicked">
      </div>
      <div v-if="showsMacMaterial" class="material-setting">
        <span id="panel-material">Материал панели</span>
        <div class="material-options" role="radiogroup" aria-labelledby="panel-material">
          <label v-for="item in (['glass','matte'] as const)" :key="item">
            <input type="radio" name="panel-material" :value="item" :checked="form.theme_material === item" @change="changeAppearance('theme_material', item)">
            {{ item === 'glass' ? 'Liquid Glass' : 'Матовый' }}
          </label>
        </div>
      </div>
    </fieldset>
    <fieldset v-if="section === 'general'" class="preference-section" :disabled="prefsBusy">
      <legend>Мини-виджет</legend>
      <div class="preference-well">
        <label class="tray-settings-check">
          <span>Показывать плавающий мини-виджет</span>
          <input type="checkbox" v-model="form.widget_enabled" @change="changeAppearance('widget_enabled', form.widget_enabled)">
        </label>
        <WidgetSizePicker :model-value="form.widget_size" @update:model-value="value => changeAppearance('widget_size', value)" />
      </div>
      <p v-if="themeCatalog?.host_os === 'macos'" class="tray-card-meta">Системный виджет «К разбору» можно добавить через меню рабочего стола «Изменить виджеты».</p>
    </fieldset>
    <fieldset v-if="section === 'general'" class="preference-section preference-advanced" :disabled="prefsBusy">
      <legend>Поведение панели</legend>
    <label class="tray-settings-row">
      <span>Стиль платформы</span>
      <select v-model="form.theme_surface" class="tray-input" @change="changeAppearance('theme_surface', form.theme_surface)">
        <option value="auto">Авто ({{ hostOsLabel }})</option>
        <option value="macos">macOS</option>
        <option value="windows">Windows</option>
        <option value="linux">Linux</option>
        <option value="omarchy">Omarchy (без скруглений)</option>
      </select>
    </label>

    <label class="tray-settings-check">
      <span>Короткий звук при срочной карточке</span>
      <input v-model="form.sound_enabled" type="checkbox">
    </label>

    <label class="tray-settings-check">
      <span>Запускать при входе в систему</span>
      <input v-model="form.autostart" type="checkbox">
    </label>

    <div class="tray-settings-row">
      <span>Тихий режим (прячет срочные бейджи на время)</span>
      <div class="tray-card-actions">
        <button type="button" class="tray-chip-btn" @click="emit('setQuiet', 60)">На 1 час</button>
        <button type="button" class="tray-chip-btn" @click="emit('setQuiet', 180)">На 3 часа</button>
        <button v-if="quietUntil" type="button" class="tray-chip-btn" @click="emit('setQuiet', null)">
          Выключить
        </button>
      </div>
    </div>

    </fieldset>
    <fieldset v-if="section === 'voice'" class="preference-section" :disabled="prefsBusy">
      <legend>Голосовой ввод</legend>
      <div class="preference-well">
        <label class="tray-settings-row">
          <span>Микрофон для голосового ввода</span>
          <select v-model="form.mic_device" class="tray-input">
            <option value="">Системный по умолчанию</option>
            <option v-for="dev in micDevices ?? []" :key="dev" :value="dev">{{ dev }}</option>
          </select>
        </label>
      </div>
    </fieldset>
    <fieldset v-if="section === 'voice'" class="preference-section" :disabled="prefsBusy">
      <legend>Сочетания клавиш</legend>
      <div class="preference-well voice-shortcuts">
        <div class="tray-settings-row">
          <label for="voice-hotkey">Открыть или скрыть панель</label>
          <input id="voice-hotkey" v-model="form.hotkey" type="text" class="tray-input">
          <div class="tray-card-actions">
            <button
              v-for="preset in HOTKEY_PRESETS"
              :key="preset.value"
              type="button"
              class="tray-chip-btn"
              @click="form.hotkey = preset.value"
            >
              {{ preset.label }}
            </button>
          </div>
        </div>
        <dl>
          <dt>Поиск в ленте</dt><dd>⌘F</dd>
          <dt>Действия с сигналом</dt><dd>⌘K</dd>
        </dl>
      </div>
    </fieldset>
    <div class="tray-card-actions">
      <button type="submit" class="tray-btn" :disabled="prefsBusy || !dirty">{{ saving ? 'Сохраняю…' : 'Сохранить' }}</button>
    </div>
  </form>

  <details v-if="section === 'general' && (openThemesDir || refreshThemes || customThemes.some(pack => !pack.readonly))" class="palette-management">
    <summary>Управление палитрами</summary>
    <div class="tray-card-actions">
      <button v-if="openThemesDir" type="button" class="tray-chip-btn" @click="openThemesDir()">Открыть папку тем</button>
      <button v-if="refreshThemes" type="button" class="tray-chip-btn" :disabled="prefsBusy" @click="onRefreshThemes">Обновить</button>
    </div>
    <div v-for="pack in customThemes.filter(item => !item.readonly)" :key="pack.id" class="tray-theme-custom-item">
      <span>{{ pack.name }}</span>
      <button v-if="deleteTheme" type="button" class="tray-quiet-btn" :disabled="prefsBusy" @click="onDeleteTheme(pack.id)">Удалить</button>
    </div>
  </details>
  <div v-if="section === 'general'" class="tray-settings-row">
    <button ref="diagnosticsButton" type="button" class="tray-chip-btn" :aria-expanded="diagnosticsOpen" @click="diagnosticsOpen = !diagnosticsOpen">
      {{
        diagnosticsOpen
          ? 'Скрыть диагностику'
          : `Диагностика связи${diagnostics?.length ? ` (${diagnostics.length})` : ''}`
      }}
    </button>
    <div v-if="diagnosticsOpen" class="tray-diagnostics-box" @keydown.esc.stop.prevent="closeDiagnostics">
      <div class="tray-card-meta">
        Сервер: {{ serverId || 'не задан' }} · Связь: {{ connected ? 'активна' : 'нет связи' }}
      </div>
      <div v-if="diagnostics && diagnostics.length > 0" class="tray-diagnostics-list">
        <div
          v-for="(entry, idx) in [...diagnostics].reverse()"
          :key="`${entry.ts_ms}-${idx}`"
          class="tray-diagnostic-item"
        >
          <strong>[{{ entry.code || entry.source }}]</strong> {{ entry.detail }}
        </div>
        <div class="tray-card-actions">
          <button type="button" class="tray-quiet-link" @click="emit('clearDiagnostics')">
            Очистить журнал
          </button>
        </div>
      </div>
      <p v-else class="tray-card-meta">Технических ошибок за текущую сессию нет.</p>
    </div>
  </div>
  <p v-if="section === 'general' && appVersion" class="tray-card-meta">Версия: {{ appVersion }}</p>
</template>

<style scoped>
.voice-shortcuts dl { display: grid; grid-template-columns: 1fr auto; margin: 5px 0 0; }
.voice-shortcuts dt, .voice-shortcuts dd { margin: 0; padding: 7px 0; border-top: .5px solid var(--soft-line); }
.voice-shortcuts dd { color: var(--sub); font-variant-numeric: tabular-nums; }
</style>

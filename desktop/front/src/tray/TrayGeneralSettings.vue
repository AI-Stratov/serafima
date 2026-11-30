<script setup lang="ts">
import {computed, nextTick, reactive, ref, watch} from 'vue';
import {formatError} from './errors';
import type {ContextRule, DiagnosticEntry, HotkeyState, TrayPrefs, TrayTransport} from './types';

const HOTKEY_PRESETS = [
  {label: 'Option+Space', value: 'Alt+Space'},
  {label: 'Cmd+Shift+V', value: 'CommandOrControl+Shift+V'},
  {label: 'Cmd+Shift+K', value: 'CommandOrControl+Shift+K'},
];

const props = defineProps<{
  prefs: TrayPrefs;
  hotkey: HotkeyState;
  autostartEnabled: boolean;
  quietUntil: string | null;
  rules: ContextRule[];
  savePrefs: (prefs: Parameters<TrayTransport['savePrefs']>[0]) => Promise<boolean>;
  toggleRule: (ruleId: string, enabled: boolean) => Promise<void>;
  addRule: (input: {
    scope_kind: 'global' | 'project';
    project_key?: string | null;
    text: string;
  }) => Promise<unknown>;
  micDevices?: string[];
  appVersion?: string;
  diagnostics?: DiagnosticEntry[];
  serverId?: string;
  connected?: boolean;
}>();

const emit = defineEmits<{
  setQuiet: [minutes: number | null];
  clearDiagnostics: [];
}>();

const savedForm = computed(() => ({
  hotkey: props.prefs.hotkey,
  sound_enabled: props.prefs.sound_enabled,
  autostart: props.autostartEnabled,
  theme: props.prefs.theme,
  widget_enabled: Boolean(props.prefs.widget_enabled),
  mic_device: props.prefs.mic_device ?? '',
}));
const form = reactive({...savedForm.value});
const formKeys = Object.keys(form) as (keyof typeof form)[];
const dirty = computed(() => formKeys.some(key => form[key] !== savedForm.value[key]));
const saving = ref(false);
const pendingRules = reactive(new Set<string>());
const rulesButton = ref<HTMLButtonElement>();
const diagnosticsButton = ref<HTMLButtonElement>();

const rulesOpen = ref(false);
const diagnosticsOpen = ref(false);
const ruleForm = reactive({
  scopeKind: 'global' as 'global' | 'project',
  projectKey: '',
  text: '',
  busy: false,
  error: '',
});

function mergePristine(previous: typeof form, current: typeof form): void {
  for (const key of formKeys) {
    if (form[key] === previous[key]) Object.assign(form, {[key]: current[key]});
  }
}

watch(savedForm, (next, previous) => mergePristine(previous, next));

async function submitGeneral(): Promise<void> {
  if (saving.value || !dirty.value) return;
  const submitted = {...form};
  saving.value = true;
  try {
    if (await props.savePrefs({...submitted, mic_device: submitted.mic_device.trim() || null})) {
      await nextTick();
      mergePristine(submitted, savedForm.value);
    }
  } finally {
    saving.value = false;
  }
}

async function changeRule(rule: ContextRule, event: Event): Promise<void> {
  const input = event.currentTarget as HTMLInputElement;
  const enabled = input.checked;
  input.checked = rule.enabled;
  if (pendingRules.has(rule.rule_id)) return;
  pendingRules.add(rule.rule_id);
  try {
    await props.toggleRule(rule.rule_id, enabled);
  } finally {
    pendingRules.delete(rule.rule_id);
  }
}

function scopeLabel(rule: ContextRule): string {
  if (rule.scope_kind === 'global') return 'Общее правило';
  if (rule.scope_kind === 'project') return rule.project_key ? `Проект ${rule.project_key}` : 'Для проекта';
  return rule.task_kind ? `Задача ${rule.task_kind}` : 'Для задачи';
}

function closeRules(): void {
  rulesOpen.value = false;
  rulesButton.value?.focus();
}

function closeDiagnostics(): void {
  diagnosticsOpen.value = false;
  diagnosticsButton.value?.focus();
}

async function onAddRule(): Promise<void> {
  const cleanText = ruleForm.text.trim();
  const cleanProject = ruleForm.projectKey.trim();
  if (!cleanText || (ruleForm.scopeKind === 'project' && !cleanProject)) {
    return;
  }
  ruleForm.busy = true;
  ruleForm.error = '';
  try {
    await props.addRule({
      scope_kind: ruleForm.scopeKind,
      project_key: ruleForm.scopeKind === 'project' ? cleanProject : null,
      text: cleanText,
    });
    ruleForm.text = '';
    ruleForm.projectKey = '';
  } catch (err) {
    ruleForm.error = formatError(err);
  } finally {
    ruleForm.busy = false;
  }
}
</script>

<template>
  <div v-if="hotkey.conflict" class="tray-banner tray-banner--error">
    {{ hotkey.conflict }}
  </div>

  <form class="tray-settings" @submit.prevent="submitGeneral">
    <label class="tray-settings-row">
      <span>Сочетание клавиш вызова</span>
      <input v-model="form.hotkey" type="text" class="tray-input">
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
    </label>

    <label class="tray-settings-row">
      <span>Тема окна</span>
      <select v-model="form.theme" class="tray-input">
        <option value="auto">Системная</option>
        <option value="light">Светлая</option>
        <option value="dark">Тёмная</option>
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

    <label class="tray-settings-check">
      <span>Показывать мини-виджет на экране</span>
      <input v-model="form.widget_enabled" type="checkbox">
    </label>

    <label class="tray-settings-row">
      <span>Микрофон для голосового ввода</span>
      <select v-model="form.mic_device" class="tray-input">
        <option value="">Системный по умолчанию</option>
        <option v-for="dev in micDevices ?? []" :key="dev" :value="dev">{{ dev }}</option>
      </select>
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

    <div class="tray-card-actions">
      <button type="submit" class="tray-btn" :disabled="saving || !dirty">{{ saving ? 'Сохраняю…' : 'Сохранить' }}</button>
    </div>
  </form>

  <div class="tray-settings-row">
    <button ref="rulesButton" type="button" class="tray-chip-btn" :aria-expanded="rulesOpen" @click="rulesOpen = !rulesOpen">
      {{ rulesOpen ? `Скрыть правила Симы (${rules.length})` : `Правила Симы (${rules.length})` }}
    </button>
    <div v-if="rulesOpen" class="tray-rules-list" @keydown.esc.stop.prevent="closeRules">
      <div class="tray-rule-add">
        <select v-model="ruleForm.scopeKind" class="tray-input">
          <option value="global">Общее</option>
          <option value="project">По проекту</option>
        </select>
        <input
          v-if="ruleForm.scopeKind === 'project'"
          v-model="ruleForm.projectKey"
          type="text"
          class="tray-input"
          placeholder="Ключ проекта, например web"
        >
        <input
          v-model="ruleForm.text"
          type="text"
          class="tray-input"
          placeholder="Например: не шуметь про автоген-файлы"
        >
        <div class="tray-card-actions">
          <button
            type="button"
            class="tray-btn tray-btn--sm"
            :disabled="ruleForm.busy || !ruleForm.text.trim() || (ruleForm.scopeKind === 'project' && !ruleForm.projectKey.trim())"
            @click="onAddRule"
          >
            {{ ruleForm.busy ? 'Добавляю…' : 'Добавить правило' }}
          </button>
        </div>
        <div v-if="ruleForm.error" class="tray-banner tray-banner--error">
          {{ ruleForm.error }}
        </div>
      </div>
      <p v-if="rules.length === 0" class="tray-card-meta">Пока нет сохранённых правил.</p>
      <label v-for="rule in rules" :key="rule.rule_id" class="tray-rule-item">
        <span>
          <strong>{{ scopeLabel(rule) }}</strong>
          {{ rule.text }}
          <span
            v-if="!rule.enabled && rule.source?.startsWith('feedback:')"
            class="tray-pill-muted"
          >
            предложено по отзыву
          </span>
        </span>
        <input
          type="checkbox"
          :checked="rule.enabled"
          :disabled="pendingRules.has(rule.rule_id)"
          @change="changeRule(rule, $event)"
        >
      </label>
    </div>
  </div>
  <div class="tray-settings-row">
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
  <p v-if="appVersion" class="tray-card-meta">Версия: {{ appVersion }}</p>
</template>


<style scoped>
.tray-rule-item > span { min-width: 0; overflow-wrap: anywhere; }
.tray-rule-item > input { flex: 0 0 auto; }
</style>

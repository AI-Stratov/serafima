<!-- Правила показа карточек и их области действия. -->
<script setup lang="ts">
import {computed, nextTick, reactive, ref} from 'vue';
import {formatError} from './errors';
import type {ContextRule, RuleUpsertInput} from './types';

const props = defineProps<{
  rules: ContextRule[];
  toggleRule: (id: string, enabled: boolean) => Promise<void>;
  addRule: (input: RuleUpsertInput) => Promise<unknown>;
}>();

const pending = reactive(new Set<string>());
const editing = ref(false);
const addButton = ref<HTMLButtonElement | null>(null);
const textInput = ref<HTMLInputElement | null>(null);
const scope = ref<RuleUpsertInput['scope_kind']>('global');
const project = ref('');
const text = ref('');
const saving = ref(false);
const error = ref('');
const canSave = computed(() => !saving.value && Boolean(text.value.trim()) && (scope.value !== 'project' || Boolean(project.value.trim())));

function scopeLabel(rule: ContextRule): string {
  if (rule.scope_kind === 'global') return 'Общее правило';
  if (rule.scope_kind === 'project') return rule.project_key ? `Проект ${rule.project_key}` : 'Для проекта';
  return rule.task_kind ? `Задача ${rule.task_kind}` : 'Для задачи';
}

async function changeRule(rule: ContextRule, event: Event): Promise<void> {
  const input = event.currentTarget as HTMLInputElement;
  const enabled = input.checked;
  input.checked = rule.enabled;
  if (pending.has(rule.rule_id)) return;
  pending.add(rule.rule_id);
  try { await props.toggleRule(rule.rule_id, enabled); }
  finally { pending.delete(rule.rule_id); }
}

async function startEditing(): Promise<void> {
  editing.value = true;
  await nextTick();
  textInput.value?.focus();
}

async function finishEditing(): Promise<void> {
  editing.value = false;
  scope.value = 'global';
  project.value = text.value = error.value = '';
  await nextTick();
  addButton.value?.focus();
}

async function save(): Promise<void> {
  if (!canSave.value) return;
  saving.value = true;
  error.value = '';
  try {
    await props.addRule({scope_kind: scope.value, project_key: scope.value === 'project' ? project.value.trim() : null, text: text.value.trim()});
    await finishEditing();
  } catch (cause) {
    error.value = formatError(cause);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <div class="general-preferences">
    <fieldset class="preference-section">
      <legend>Правила показа</legend>
      <div class="preference-well tray-rules-list">
        <p v-if="!rules.length" class="tray-card-meta">Правил пока нет. Их можно добавить здесь или через «Настроить показ…» у сигнала.</p>
        <label v-for="rule in rules" :key="rule.rule_id" class="tray-settings-check rule-setting">
          <span><strong>{{ rule.text }}</strong><small>{{ scopeLabel(rule) }}{{ !rule.enabled && rule.source?.startsWith('feedback:') ? ' · предложено по отзыву' : '' }}</small></span>
          <input type="checkbox" :checked="rule.enabled" :disabled="pending.has(rule.rule_id)" @change="changeRule(rule, $event)" />
        </label>
      </div>
      <div class="tray-card-actions">
        <button ref="addButton" v-show="!editing" type="button" class="tray-chip-btn" :aria-expanded="editing" @click="startEditing">Добавить правило</button>
      </div>
      <form v-if="editing" class="new-rule preference-well" @submit.prevent="save" @keydown.esc.stop.prevent="!saving && finishEditing()">
        <label class="tray-settings-row"><span>Правило</span><input ref="textInput" v-model="text" type="text" class="tray-input" :disabled="saving"></label>
        <label class="tray-settings-row"><span>Где применять</span><select v-model="scope" class="tray-input" :disabled="saving">
          <option value="global">Везде</option><option value="project">В проекте</option>
        </select></label>
        <label v-if="scope === 'project'" class="tray-settings-row"><span>Ключ проекта</span><input v-model="project" class="tray-input" :disabled="saving"></label>
        <p v-if="error" class="tray-banner tray-banner--error" role="status">{{ error }}</p>
        <div class="tray-card-actions">
          <button type="submit" class="tray-btn" :disabled="!canSave">{{ saving ? 'Сохраняю…' : 'Сохранить' }}</button>
          <button type="button" class="tray-quiet-btn" :disabled="saving" @click="finishEditing">Отмена</button>
        </div>
      </form>
    </fieldset>
  </div>
</template>

<style scoped>
.rule-setting > span { display: grid; min-width: 0; gap: 2px; overflow-wrap: anywhere; }
.rule-setting + .rule-setting { border-top: .5px solid var(--soft-line); }
.rule-setting strong { font-weight: 520; }
.rule-setting small { font-size: 11px; color: var(--sub); }
.rule-setting input { flex: none; }
.new-rule { display: grid; gap: 10px; }
</style>

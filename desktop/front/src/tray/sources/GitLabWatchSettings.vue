<script setup lang="ts">
import {nextTick, reactive, ref, watch} from 'vue';
import type {GitLabWatchInput, GitLabWatchState} from '../types';
import type {ActionFeedbackRunner} from '../useActionFeedback';

const props = defineProps<{
  state: GitLabWatchState;
  configured: boolean;
  configure: (input: GitLabWatchInput) => Promise<unknown>;
  confirm?: (id: string) => Promise<void>;
  feedback: ActionFeedbackRunner;
}>();

function formValues(state: GitLabWatchState) {
  return {
    enabled: Boolean(state.enabled),
    urls: state.projects?.map(project => project.instance_url.replace(/\/$/, '') + '/' + project.path_with_namespace).join('\n') ?? state.url ?? '',
    discover: Boolean(state.discover_account),
    publish: Boolean(state.auto_publish),
  };
}

const form = reactive(formValues(props.state));
const dirty = ref(false);
watch(() => props.state, state => {
  if (!dirty.value) Object.assign(form, formValues(state));
});

function save(): Promise<void> {
  return props.feedback.run(async () => {
    const scoped = Array.isArray(props.state.projects);
    const scope = !form.enabled ? {urls: [], discover_account: false, auto_publish: false} : {
      urls: form.urls.split(/\s+/).filter(Boolean), discover_account: form.discover, auto_publish: form.publish,
    };
    await props.configure({
      enabled: form.enabled,
      url: !scoped && form.enabled ? form.urls.trim() || null : null,
      ...(scoped ? {scope} : {}),
    });
    dirty.value = false;
    await nextTick();
    Object.assign(form, formValues(props.state));
    return form.enabled ? 'Наблюдение за запросами на слияние включено' : 'Наблюдение выключено';
  });
}

function watchReasonLabel(code: string): string {
  switch (code) {
    case 'account_changed': return 'Аккаунт GitLab изменился. Проверь подключение и включи наблюдение снова.';
    case 'not_configured': return 'Для наблюдения нужен токен GitLab.';
    case 'rate_limited': return 'GitLab ограничил частоту запросов. Наблюдение продолжится позже.';
    case 'gitlab_timeout': return 'GitLab не ответил при проверке новых запросов на слияние.';
    case 'watch_item_capacity': return 'Очередь наблюдения заполнена. Новые запросы появятся после обработки текущих.';
    default: return 'Не удалось обновить наблюдение. Проверь подключение к GitLab.';
  }
}
</script>

<template>
<p v-if="state.reason_code" class="tray-card-meta" role="status">
  {{ watchReasonLabel(state.reason_code) }}
</p>
<label class="tray-settings-check">
  <span>Следить за входящими запросами на слияние</span>
  <input v-model="form.enabled" type="checkbox" @change="dirty = true">
</label>
<template v-if="Array.isArray(state.projects)">
  <label class="tray-settings-row">
    <span>Мои проекты GitLab, по одной ссылке на строку</span>
    <textarea v-model="form.urls" class="tray-input" rows="3" @input="dirty = true" />
  </label>
  <label class="tray-settings-check">
    <input v-model="form.discover" type="checkbox" @change="dirty = true">
    Искать мои MR и назначения в других проектах
  </label>
  <label class="tray-settings-check">
    <input v-model="form.publish" type="checkbox" @change="dirty = true">
    Публиковать ревью в моих проектах и моих MR автоматически. Для чужого MR спрашивать меня.
  </label>
  <div v-for="item in state.awaiting_confirmation ?? []" :key="item.inbox_id" class="tray-settings-row">
    <span>{{ item.mr_url }} · {{ item.title }} · {{ item.revision_sha256.slice(0, 8) }}</span>
    <button v-if="confirm" type="button" class="tray-chip-btn" :disabled="feedback.state.busy"
      @click="feedback.run(async () => { await confirm!(item.inbox_id); return 'Ревью разрешено'; })">
      {{ state.auto_publish ? 'Проверить и опубликовать ревью' : 'Проверить MR' }}
    </button>
  </div>
</template>
<label v-else class="tray-settings-row">
  <span>Ссылка на проект или запрос на слияние</span>
  <input
    v-model="form.urls"
    type="url"
    class="tray-input"
    placeholder="https://gitlab.company.ru/team/service"
    @input="dirty = true"
  >
</label>
<div class="tray-card-actions">
  <button
    type="button"
    class="tray-chip-btn"
    :disabled="feedback.state.busy || !state.available || !configured"
    @click="save"
  >
    Сохранить наблюдение
  </button>
</div>
</template>

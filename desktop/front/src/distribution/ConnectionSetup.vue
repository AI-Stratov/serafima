<template>
  <main class="connection-setup" data-testid="connection-setup">
    <section class="connection-card">
      <h1>{{ blocked ? 'Не удалось открыть Серафиму' : saved ? 'Подключение сохранено' : 'Подключение к Серафиме' }}</h1>
      <p v-if="blocked" data-testid="connection-blocked">{{ connectionMessage(issue) }}</p>
      <template v-else-if="saved">
        <p role="status">Перезапустите приложение, чтобы открыть чат.</p>
        <button data-testid="connection-restart" :disabled="restarting" @click="restart">{{ restarting ? 'Открываем чат...' : 'Открыть чат' }}</button>
      </template>
      <form v-else @submit.prevent="save">
        <p>Вставьте данные сервера, которые вам передал администратор, и свой ключ доступа.</p>
        <label for="connection-descriptor">Данные сервера</label>
        <textarea id="connection-descriptor" v-model="descriptor" data-testid="connection-descriptor" :disabled="busy || uncertain" rows="6" autocomplete="off" autocapitalize="off" :spellcheck="false" aria-describedby="connection-descriptor-help" />
        <p id="connection-descriptor-help" class="connection-hint">Данные подключения в формате JSON. Ключ доступа вводится отдельно.</p>
        <label for="connection-token">Ключ доступа</label>
        <input id="connection-token" ref="tokenInput" v-model="token" data-testid="connection-token" type="password" :disabled="busy || uncertain" autocomplete="off" autocapitalize="off" :spellcheck="false" aria-describedby="connection-token-help">
        <p id="connection-token-help" class="connection-hint">Ключ сохранится только после проверки подключения.</p>
        <button data-testid="connection-submit" type="submit" :disabled="!canSubmit">{{ busy ? 'Проверяем подключение...' : 'Подключить' }}</button>
        <button v-if="uncertain" data-testid="connection-check-saved" type="button" :disabled="busy" @click="checkSaved">Проверить сохранение</button>
        <p v-if="busy" role="status">Проверяем сервер и ключ доступа.</p>
      </form>
      <p v-if="error" role="alert" data-testid="connection-error">{{ error }}</p>
      <div class="connection-support">
        <button data-testid="connection-support" :disabled="reportBusy || busy" @click="loadReport">{{ reportBusy ? 'Готовим отчёт...' : 'Диагностика' }}</button>
        <p v-if="reportError" role="alert" data-testid="connection-report-error">{{ reportError }}</p>
        <template v-if="report">
          <label for="connection-report">Отчёт для поддержки</label>
          <p class="connection-hint">В отчёте нет ключей доступа и переписки. Передайте его администратору вместе с описанием проблемы.</p>
          <textarea id="connection-report" ref="reportInput" data-testid="connection-report" :value="report" readonly rows="10" />
          <button data-testid="connection-select-report" @click="reportInput?.select()">Выделить отчёт</button>
        </template>
      </div>
    </section>
  </main>
</template>

<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from 'vue';
import {connectionMessage, connectionStatus, restartConnection, setupConnection, supportReport} from './connection';

const props = defineProps<{state: 'setup_required' | 'blocked'; issue: string | null}>();
const descriptor = ref('');
const token = ref('');
const tokenInput = ref<HTMLInputElement>();
const reportInput = ref<HTMLTextAreaElement>();
const blocked = ref(props.state === 'blocked');
const issue = ref(props.issue);
const busy = ref(false);
const uncertain = ref(false);
const saved = ref(false);
const restarting = ref(false);
const error = ref('');
const report = ref('');
const reportError = ref('');
const reportBusy = ref(false);
let disposed = false;
const canSubmit = computed(() => !blocked.value && !busy.value && !uncertain.value && descriptor.value.trim().length > 0 && new TextEncoder().encode(descriptor.value).length <= 16384 && /^[!-~]{1,16384}$/.test(token.value));

function clearToken(): void {
  token.value = '';
  if (tokenInput.value) tokenInput.value.value = '';
}

async function checkSaved(): Promise<void> {
  if (busy.value || disposed) return;
  busy.value = true;
  clearToken();
  try {
    const status = await connectionStatus();
    if (disposed) return;
    if (status.state === 'ready') {saved.value = true; error.value = ''; uncertain.value = false;}
    else if (status.state === 'blocked') {blocked.value = true; issue.value = status.issue; error.value = '';}
    else {uncertain.value = false;}
  } catch {
    if (!disposed) {uncertain.value = true; error.value = connectionMessage('outcome_unknown');}
  } finally {if (!disposed) busy.value = false;}
}

async function save(): Promise<void> {
  if (!canSubmit.value || disposed) return;
  const submitted = token.value;
  clearToken();
  busy.value = true;
  error.value = '';
  try {
    await setupConnection(descriptor.value, submitted);
    if (!disposed) saved.value = true;
  } catch (reason) {
    if (disposed) return;
    error.value = connectionMessage(reason);
    uncertain.value = true;
    busy.value = false;
    await checkSaved();
  } finally {if (!disposed) busy.value = false;}
}

async function restart(): Promise<void> {
  if (!saved.value || restarting.value || disposed) return;
  restarting.value = true;
  error.value = '';
  try {await restartConnection();}
  catch {if (!disposed) {error.value = connectionMessage('restart_unavailable'); restarting.value = false;}}
}

async function loadReport(): Promise<void> {
  if (reportBusy.value || busy.value || disposed) return;
  clearToken();
  reportBusy.value = true;
  reportError.value = '';
  try {const value = await supportReport(); if (!disposed) report.value = value;}
  catch {if (!disposed) reportError.value = 'Не удалось подготовить отчёт. Закройте приложение и попробуйте снова.';}
  finally {if (!disposed) reportBusy.value = false;}
}

onMounted(() => window.addEventListener('pagehide', clearToken));
onBeforeUnmount(() => {disposed = true; clearToken(); window.removeEventListener('pagehide', clearToken);});
</script>

<style scoped>
.connection-setup {height: 100%; overflow: auto; box-sizing: border-box; padding: clamp(12px, 4vw, 32px); color: var(--ink); font-family: var(--font-main, Commissioner, system-ui, sans-serif);}
.connection-card {max-width: 640px; margin: 0 auto; display: grid; gap: 14px;}
h1 {font-size: clamp(22px, 4vw, 28px); margin: 8px 0;}
p {margin: 0; line-height: 1.5; overflow-wrap: anywhere;}
form, .connection-support {display: grid; gap: 12px; min-width: 0;}
label {font-weight: 500;}
input, textarea {box-sizing: border-box; width: 100%; min-width: 0; padding: 10px 12px; border: 1px solid var(--edge, #7776); border-radius: 7px; background: var(--glass, #7771); color: inherit; font: inherit; font-size: 14px;}
textarea {resize: vertical; overflow-wrap: anywhere;}
button {width: fit-content; max-width: 100%; padding: 8px 14px; border: 1px solid var(--edge, #7776); border-radius: 8px; background: var(--glass, #7771); color: inherit; font: inherit; cursor: pointer;}
button:disabled {opacity: .55; cursor: default;}
button:focus-visible, input:focus-visible, textarea:focus-visible {outline: 2px solid var(--accent, #5388df); outline-offset: 2px;}
[role="alert"] {color: var(--danger, #bb3450);}
.connection-hint {font-size: 13px; color: var(--muted);}
.connection-support {border-top: 1px solid var(--edge, #7776); padding-top: 16px;}
</style>

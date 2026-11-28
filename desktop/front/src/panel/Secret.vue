<script setup>
import {onMounted, ref} from 'vue';
import SButton from '../components/SButton.vue';
import {usePanel} from './store.js';

const {state, sendSecret, secretFile, cancelSecret} = usePanel();
const field = ref(null);
const pick = ref(null);
const shown = ref(false);

function eye() {
  shown.value = !shown.value;
  field.value.focus();
}

function picked(e) {
  secretFile(e.target.files[0]);
  e.target.value = '';
}

onMounted(() => field.value.focus());
</script>

<template>
  <form class="s-vault s-glass secret" @submit.prevent="sendSecret(state.secretText)">
    <div class="top">
      <span class="s-seal"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2.5" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg></span>
      <span class="for"><b>Секрет для {{ state.secret }}</b><small>сразу в хранилище, в разговор не попадёт</small></span>
      <SButton icon aria-label="Не сейчас" title="Не сейчас" @click="cancelSecret">
        <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" /></svg>
      </SButton>
    </div>
    <div class="row">
      <span class="well">
        <input ref="field" v-model="state.secretText" :type="shown ? 'text' : 'password'" aria-label="Секрет" placeholder="Вставь токен или пароль" autocomplete="off" spellcheck="false">
        <SButton icon aria-label="Показать" title="Показать" @click="eye">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></svg>
        </SButton>
      </span>
      <SButton title="Секрет файлом, например kubeconfig" @click="pick.click()">Файл</SButton>
      <SButton type="submit" primary>Сохранить</SButton>
    </div>
    <input ref="pick" type="file" hidden @change="picked">
  </form>
</template>

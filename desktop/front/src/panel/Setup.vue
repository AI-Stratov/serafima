<script setup>
import {onMounted, ref} from 'vue';
import SButton from '../components/SButton.vue';
import SButtons from '../components/SButtons.vue';
import {usePanel} from './store.js';

const {state, pair, showSetup} = usePanel();
const s = state.setup;
const key = ref(null);
onMounted(() => key.value.focus());
</script>

<template>
  <form class="s-setup s-glass" @submit.prevent="pair">
    <strong>Связь с сервером Симы</strong>
    <label>Ключ связи<input ref="key" v-model="s.key" class="s-field" type="password" placeholder="serafima:…" autocomplete="off" spellcheck="false"></label>
    <small>На сервере: <code>sudo serafima pair</code>, ключ вставить сюда.</small>
    <SButton link @click="s.manual = !s.manual">Настроить вручную</SButton>
    <template v-if="s.manual">
      <label>Адрес сервера<input v-model="s.url" class="s-field" placeholder="wss://192.168.1.10:7878/ws" autocomplete="off" spellcheck="false"></label>
      <label>Отпечаток сертификата<input v-model="s.print" class="s-field" placeholder="пусто - сертификат от удостоверяющего центра" autocomplete="off" spellcheck="false"></label>
      <label>Токен клиента<input v-model="s.token" class="s-field" type="password" :placeholder="s.tokenHint" autocomplete="off"></label>
    </template>
    <p v-if="s.error" class="err">{{ s.error }}</p>
    <SButtons>
      <SButton @click="showSetup(false)">Отмена</SButton>
      <SButton type="submit" primary>Подключиться</SButton>
    </SButtons>
  </form>
</template>

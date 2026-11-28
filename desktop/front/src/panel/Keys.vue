<script setup>
import {usePanel} from './store.js';

const {state, pickKey, newConnection} = usePanel();
</script>

<template>
  <section class="s-vault s-glass keys">
    <div class="head">
      <span class="s-seal"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2.5" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg></span>
      <b>Отдать секрет</b>
    </div>
    <p class="hint">Выбери подключение - появится поле для секрета, а уже набранное в строке ввода перенесётся туда. Секрет уйдёт сразу в хранилище и в разговор не попадёт.</p>
    <div class="list">
      <button v-for="k in state.keys" :key="k.id" type="button" @click="pickKey(k)">
        <b>{{ k.name }}</b><span class="kid">{{ k.id }}</span><span class="state" :class="{stored: k.stored}">{{ k.stored ? 'сохранён' : 'нет секрета' }}</span>
      </button>
      <button type="button" class="new" @click="newConnection"><b>＋ Новое подключение</b><small>Сима спросит адрес и попросит секрет</small></button>
    </div>
  </section>
</template>

<style scoped>
.list button>*{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.list button>b,.list button>.state{flex:none}
.new{color:var(--muted)}
.new small{margin-left:auto;font-size:12px}
</style>

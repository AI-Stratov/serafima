<script setup>
import {nextTick, onMounted, ref, watch} from 'vue';
import SButton from '../components/SButton.vue';
import {IMAGE_KINDS, usePanel} from './store.js';

defineProps({placeholder: {type: String, default: 'Напиши Симе…'}});
const {state, submit, attachImage, toggleKeys, mic, addMenu, goalMode} = usePanel();
const input = ref(null);
const pick = ref(null);


const tall = ref(false);
async function fit() {
  const el = input.value;
  if (!state.text) tall.value = false;
  el.style.height = 'auto';
  if (!tall.value && el.scrollHeight > 40) {
    tall.value = true;
    await nextTick();
    el.style.height = 'auto';
  }
  el.style.height = `${Math.min(el.scrollHeight, 176)}px`;
}
watch(() => state.text, () => nextTick(fit));
watch(() => state.focus, () => input.value?.focus());
onMounted(() => input.value.focus());

function enter(e) {
  if (e.key !== 'Enter' || e.shiftKey || e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  submit(e.metaKey || e.ctrlKey);
}

function paste(e) {
  const file = [...e.clipboardData.files].find(f => IMAGE_KINDS.includes(f.type));
  if (!file) return;
  e.preventDefault();
  attachImage(file);
}

function add(e) {
  const r = e.currentTarget.getBoundingClientRect();
  addMenu(r.left, r.top - 4, () => pick.value.click());
}

function picked(e) {
  attachImage(e.target.files[0]);
  e.target.value = '';
}
</script>

<template>
  <form class="s-composer s-glass" @submit.prevent="submit()">
    <slot />
    <div class="row" :class="{tall}">
      <div v-if="state.goalMode" class="s-mode">
        <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6.5" /><circle cx="8" cy="8" r="3.5" /><circle cx="8" cy="8" r=".6" fill="currentColor" /></svg>
        <span>Цель</span>
        <SButton icon aria-label="Выйти из режима цели" title="Выйти из режима цели (Esc)" @click="goalMode(false)">
          <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" /></svg>
        </SButton>
      </div>
      <template v-else>
        <SButton icon class="attach" aria-label="Добавить" title="Картинка или цель" @click.stop="add">＋</SButton>
        <SButton icon class="vault" :class="{on: state.keys}" aria-label="Отдать секрет" title="Отдать секрет так, чтобы он не попал в разговор" @click="toggleKeys">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="7.5" cy="15.5" r="4" /><path d="M10.4 12.6 19 4" /><path d="m15.5 7.5 2.5 2.5" /><path d="m13 10 1.8 1.8" /></svg>
        </SButton>
      </template>
      <textarea ref="input" v-model="state.text" rows="1" :aria-label="state.goalMode ? 'Цель' : 'Сообщение Симе'" :placeholder="placeholder" @keydown="enter" @paste="paste" />
      <SButton
        v-if="state.hears" icon class="mic" :class="{on: state.mic.on, wait: state.mic.wait}" :style="{'--level': state.mic.level}" aria-label="Микрофон" :title="state.mic.title"
        @pointerdown="mic.down" @pointerup="mic.up" @pointercancel="mic.up" @click="mic.click" @contextmenu.prevent.stop="mic.menu($event.clientX, $event.clientY)"
      >
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5.5 11a6.5 6.5 0 0 0 13 0" /><path d="M12 17.5V21" /></svg>
      </SButton>
      <SButton type="submit" icon primary aria-label="Отправить" title="Отправить (Enter)">➤</SButton>
    </div>
    <input ref="pick" type="file" :accept="IMAGE_KINDS.join(',')" hidden @change="picked">
  </form>
</template>

<style scoped>
textarea{max-height:176px}
.tall{flex-wrap:wrap;align-items:center}
.tall textarea{order:-1;flex:1 1 100%;padding:var(--space-4) var(--space-8)}
.tall .primary{margin-left:auto}
.vault.on{color:var(--vault)}
.mic.on{box-shadow:0 0 0 calc(2px + var(--level) * 7px) color-mix(in srgb,var(--accent) 28%,transparent);transition:box-shadow .08s linear}
.mic.wait{color:var(--accent);animation:hearing 1s ease-in-out infinite}
@keyframes hearing{50%{opacity:.4}}
</style>

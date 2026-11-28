<script setup>
import {computed, onBeforeUnmount, ref, watch} from 'vue';


const props = defineProps({items: Array, since: Number, still: Boolean});
const open = defineModel('open', {type: Boolean, default: false});

const SAID = {fail: 'не вышло: ', stall: 'без движения: ', wait: 'ещё не начат: ', you: 'ждёт тебя: '};
const MARK = {
  done: 'M5.3 8.2l1.8 1.8 3.6-3.9',
  fail: 'M5.9 5.9l4.2 4.2M10.1 5.9l-4.2 4.2',
  stall: 'M5.2 8h5.6',
  you: 'M6.3 6.3a1.8 1.8 0 1 1 2.5 1.7c-.5.2-.8.6-.8 1.1v.3',
};

const now = ref(Date.now());
let timer;
watch(() => props.since, since => {
  clearInterval(timer);
  now.value = Date.now();
  if (since) timer = setInterval(() => { now.value = Date.now(); }, 1000);
}, {immediate: true});
onBeforeUnmount(() => clearInterval(timer));

const secs = computed(() => {
  const s = props.since ? Math.round((now.value - props.since) / 1000) : 0;
  if (s < 30) return '';
  return s < 60 ? `${s} с` : `${Math.floor(s / 60)} мин ${s % 60} с`;
});


const head = computed(() => {
  const live = props.still ? -1 : props.items.findIndex(s => s.state === 'now' || s.state === 'you');
  if (live >= 0) return live;
  const past = props.items.findLastIndex(s => !['wait', 'now', 'you'].includes(s.state));
  return past >= 0 ? past : 0;
});
</script>

<template>
  <ol class="s-steps" :class="{folded: !open}" aria-label="Шаги">
    <li v-for="(step, i) in items" :key="i" :class="[step.state, {head: i === head}]">
      <svg v-if="step.state === 'now'" class="s-ico spin" viewBox="0 0 16 16" fill="none" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><circle class="track" cx="8" cy="8" r="6.5" /><path class="arc" d="M8 1.5a6.5 6.5 0 0 1 6.5 6.5" /></svg>
      <svg v-else-if="step.state === 'wait'" class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="2.2 2.4" aria-hidden="true"><circle cx="8" cy="8" r="6.5" /></svg>
      <svg v-else class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6.5" /><path :d="MARK[step.state]" /><circle v-if="step.state === 'you'" cx="8" cy="11.4" r=".5" fill="currentColor" /></svg>
      <span class="text" :role="step.state === 'now' ? 'status' : undefined"><span v-if="SAID[step.state]" class="s-sr">{{ SAID[step.state] }}</span>{{ step.text }}</span>
      <span v-if="i === head && secs" class="secs" aria-hidden="true">{{ secs }}</span>
      <button v-if="i === head && items.length > 1" type="button" class="s-btn icon" :aria-expanded="String(open)" :aria-label="open ? 'Свернуть шаги' : 'Показать все шаги'" @click="open = !open">
        <svg class="chev" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 4l5 4-5 4z" fill="currentColor" /></svg>
      </button>
    </li>
  </ol>
</template>

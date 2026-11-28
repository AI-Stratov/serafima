<script setup>
import {computed, ref} from 'vue';
import SButton from './SButton.vue';

const props = defineProps({
  text: String,

  state: String,
  why: String,

  count: {type: Number, default: 1},
  at: {type: Number, default: 0},
});
defineEmits(['pause', 'resume', 'next']);
const open = ref(false);

const said = computed(() => ({paused: 'на паузе', stuck: props.why ? `застряла: ${props.why}` : 'застряла', limit: 'дошла до предела, продолжать?'})[props.state]);
const stopped = computed(() => props.state === 'paused' || props.state === 'limit');


const TICKS = 4;
const ticks = computed(() => {
  const n = Math.min(props.count, TICKS);
  const from = Math.max(0, Math.min(props.at - n + 1, props.count - n));
  return Array.from({length: n}, (_, i) => from + i === props.at);
});
</script>

<template>
  <div class="s-goal" :class="{many: count > 1}">
    <div v-if="count > 1" class="ticks" aria-hidden="true"><i v-for="(on, i) in ticks" :key="i" :class="{on}" /></div>
    <SButton v-if="count > 1" icon class="next" aria-label="Следующая цель" title="Следующая цель" @click="$emit('next')">
      <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6.5" /><circle cx="8" cy="8" r="3.5" /><circle cx="8" cy="8" r=".6" fill="currentColor" /></svg>
    </SButton>
    <svg v-else class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6.5" /><circle cx="8" cy="8" r="3.5" /><circle cx="8" cy="8" r=".6" fill="currentColor" /></svg>
    <div class="body">
      <span class="s-sr">Цель: </span>
      <button type="button" class="text" :aria-expanded="String(open)" @click="open = !open"><span>{{ text }}</span></button>
      <p v-if="said" class="state" :class="{stuck: state !== 'paused'}">{{ said }}</p>
    </div>
    <SButton v-if="stopped" icon aria-label="Продолжить" @click="$emit('resume')">
      <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5.5 4.2v7.6L11.8 8z" /></svg>
    </SButton>
    <SButton v-else icon aria-label="Поставить на паузу" @click="$emit('pause')">
      <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4.5v7M10 4.5v7" /></svg>
    </SButton>
  </div>
</template>

<style scoped>
.text>span{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.text[aria-expanded="true"]>span{display:block}
</style>

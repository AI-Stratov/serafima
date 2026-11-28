<script setup>
import {computed} from 'vue';
import {usePanel} from './store.js';

const {state} = usePanel();
const waiting = computed(() => state.queued.map(at => state.items.find(i => i.line?.at === at && i.line.from === 'owner')?.line).filter(Boolean));
const words = line => (line.image ? ['картинка', line.text].filter(Boolean).join(': ') : line.text);
</script>

<template>
  <ul v-if="waiting.length" class="s-queue" aria-label="Ждут ответа">
    <li v-for="line in waiting" :key="line.at">
      <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6.5" /><path d="M8 4.8V8l2.2 1.4" /></svg>
      <span class="what">В очереди:</span>
      <span class="text" :title="words(line)">{{ words(line) }}</span>
    </li>
  </ul>
</template>

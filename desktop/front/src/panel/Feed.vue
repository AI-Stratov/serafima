<script setup>
import {computed, onBeforeUnmount, onMounted, ref} from 'vue';
import SSteps from '../components/SSteps.vue';
import SEmpty from '../components/SEmpty.vue';
import Line from './Line.vue';
import Deeds from './Deeds.vue';
import {usePanel} from './store.js';

const {state, goal, feed, follow, scrolled, open} = usePanel();
const el = ref(null);

const drafting = computed(() => state.items.some(i => i.draft));

const steps = computed(() => {
  if (goal.value?.steps?.length) return goal.value.steps;
  return state.busy && !drafting.value ? [{state: 'now', text: state.busy.label}] : null;
});
const still = computed(() => !!goal.value && (['paused', 'limit'].includes(goal.value.state) || state.asks.some(a => a.goal === goal.value.id)));
const empty = computed(() => state.loaded && !state.items.length && !steps.value);

function link(e) {
  const a = e.target.closest('a[data-url]');
  if (!a) return;
  e.preventDefault();
  open(a.dataset.url);
}


let watchers = [];
onMounted(() => {
  feed.value = el.value;
  const resized = new ResizeObserver(follow);
  resized.observe(el.value);
  for (const row of el.value.children) resized.observe(row);
  const grew = new MutationObserver(changes => {
    for (const c of changes) {
      if (c.target !== el.value) continue;
      c.removedNodes.forEach(n => n.nodeType === Node.ELEMENT_NODE && resized.unobserve(n));
      c.addedNodes.forEach(n => n.nodeType === Node.ELEMENT_NODE && resized.observe(n));
    }
    follow();
  });
  grew.observe(el.value, {childList: true, subtree: true, characterData: true});
  watchers = [grew, resized];
});
onBeforeUnmount(() => watchers.forEach(w => w.disconnect()));
</script>

<template>
  <main ref="el" class="s-feed" @scroll="scrolled" @click="link">
    <template v-for="item in state.items" :key="item.key">
      <div v-if="item.line && item.line.at === state.divider" class="s-unread">Непрочитанные сообщения</div>
      <Deeds v-if="item.deeds" :group="item" />
      <Line v-else :item="item" />
    </template>
    <SSteps v-if="steps" v-model:open="state.stepsOpen" :items="steps" :since="state.busy?.since" :still="still" />
    <SEmpty v-if="empty" title="Здесь будет разговор">{{ state.hears && state.mic.hold ? 'Напиши, что нужно, или зажми микрофон и скажи.' : 'Напиши, что нужно.' }}</SEmpty>
  </main>
</template>

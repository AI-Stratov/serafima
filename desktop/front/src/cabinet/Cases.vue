<script setup>
import {computed} from 'vue';
import SGroup from '../components/SGroup.vue';
import SEmpty from '../components/SEmpty.vue';
import Case from './Case.vue';
import Decision from './Decision.vue';
import Reminders from './Reminders.vue';
import Pause from './Pause.vue';
import Acceptance from './Acceptance.vue';
import Runners from './Runners.vue';
import {useCabinet} from './store.js';
import {hit} from './search.js';
import {waits} from './words.js';

const {state, opened, fold} = useCabinet();
const all = computed(() => state.overview.cases || []);

const lifted = computed(() => {
  const found = [];
  const walk = (a, top) => {
    if (a.undecided) found.push({a, top});
    (a.children || []).forEach(k => walk(k, top));
  };
  all.value.forEach(c => (c.children || []).forEach(k => walk(k, c)));
  return found;
});
const rows = computed(() => (state.overview.acceptance && state.overview.acceptance.rows) || []);
const report = a => rows.value.find(r => r.accepted == null && a.key && r.slug === a.key);
const ask = computed(() => all.value.filter(waits));
const open = computed(() => all.value.filter(c => !c.closed && !waits(c)));
const closed = computed(() => all.value.filter(c => c.closed));
const shown = computed(() => new Set(lifted.value.map(l => l.a.key).filter(Boolean)));
const listed = r => !(r.accepted == null && shown.value.has(r.slug));
</script>

<template>
  <SEmpty v-if="!all.length" title="Дел пока нет">Скажи Симе, что сделать, - дело появится здесь.</SEmpty>
  <template v-else>
    <SGroup title="Ждут тебя" data-part>
      <Case v-for="c in ask" :key="c.id" :c="c" :data-hit="hit.case(c)" />
      <Decision v-for="l in lifted" :key="l.a.id" :a="l.a" :top="l.top" :report="report(l.a)" />
      <p v-if="!ask.length && !lifted.length" class="s-hint">Решений от тебя сейчас не ждут.</p>
    </SGroup>
    <SGroup title="Открытые" data-part>
      <Case v-for="c in open" :key="c.id" :c="c" :data-hit="hit.case(c)" />
      <p v-if="!open.length" class="s-hint">Открытых дел нет.</p>
    </SGroup>
  </template>
  <SGroup title="Напоминания" data-part><Reminders /></SGroup>
  <SGroup title="Пауза" data-part><Pause /></SGroup>
  <SGroup title="Приёмка" data-part><Acceptance :listed="listed" /></SGroup>
  <SGroup v-if="closed.length" title="Закрытые недавно" data-part fold :open="opened('Закрытые недавно')" @update:open="on => fold('Закрытые недавно', on)">
    <Case v-for="c in closed" :key="c.id" :c="c" :data-hit="hit.case(c)" />
  </SGroup>
  <SGroup title="Раннеры" data-part><Runners /></SGroup>
</template>

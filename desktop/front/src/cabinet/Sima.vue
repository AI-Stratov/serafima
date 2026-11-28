<script setup>
import {computed} from 'vue';
import SGroup from '../components/SGroup.vue';
import SCard from '../components/SCard.vue';
import STally from '../components/STally.vue';
import Limits from './Limits.vue';
import Backup from './Backup.vue';
import {useCabinet} from './store.js';
import WORDS from '../words.json';

const {state, opened, fold} = useCabinet();
const PLATFORM = {limit: 0, busy: 0, queued: 0, refusals: 0, waits: 0};
const m = computed(() => state.overview.metrics || {days: 7, sections: []});
const l = computed(() => state.overview.platform || PLATFORM);
const platform = computed(() => [[`${l.value.busy} из ${l.value.limit}`, WORDS.limit.parallel], [l.value.queued, 'ждут очереди'], [l.value.refusals, 'отказов платформы'], [l.value.waits, 'отступлений']]);
const p = computed(() => state.overview.prompts);
const mrs = computed(() => (state.overview.limits || []).some(x => x.key === 'merge_requests'));
const packages = computed(() => ((p.value && p.value.packages) || []).map(k => `${k.name} ${k.version}`).join(', '));
</script>

<template>
  <SGroup title="Польза" data-part>
    <p v-if="!m.sections.length" class="s-hint">Чисел пока нет.</p>
    <SCard v-for="s in m.sections" :key="s.title">
      <table class="s-numbers">
        <thead><tr><th v-for="h in [s.title, 'сегодня', `за ${m.days} дн.`, `${m.days} дн. до них`]" :key="h">{{ h }}</th></tr></thead>
        <tbody><tr v-for="row in s.lines" :key="row.label"><td v-for="(c, i) in [row.label, row.day, row.week, row.before]" :key="i">{{ c }}</td></tr></tbody>
      </table>
      <small v-for="(n, i) in s.notes || []" :key="i">{{ n }}</small>
    </SCard>
  </SGroup>
  <SGroup title="Платформа" data-part>
    <p class="s-hint">Платформа общая с коллегами: лишняя работа ждёт очереди, а на отказ платформы Сима отступает и повторяет сама. Отказы и отступления - с запуска сервера.</p>
    <STally :cells="platform" />
    <p v-if="l.until" class="s-hint">Платформа не отвечает: Сима повторит после {{ l.until }}.</p>
    <Limits :keys="['parallel', 'night_requests', 'night_candidates']" />
  </SGroup>
  <SGroup v-if="mrs" title="GitLab" data-part>
    <p class="s-hint">Сколько MR из веток исполнителей Сима держит открытыми разом: ревью стоит команде времени. Поднимать предел - только тебе.</p>
    <Limits :keys="['merge_requests']" />
  </SGroup>
  <SGroup title="Копии" data-part><Backup /></SGroup>
  <SGroup v-if="p && p.version" title="Промпты" data-part fold :open="opened('Промпты')" @update:open="on => fold('Промпты', on)">
    <p class="s-hint">{{ packages ? `Наборы промптов: ${packages}. Версия ${p.version}.` : `Встроенные промпты, без наборов. Версия ${p.version}.` }}</p>
  </SGroup>
</template>

<script setup>
import {computed} from 'vue';
import STally from '../components/STally.vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SMore from '../components/SMore.vue';
import {useCabinet} from './store.js';
import {span, when} from './words.js';
import WORDS from '../words.json';

const props = defineProps({listed: {type: Function, default: () => true}});
const {state} = useCabinet();
const NONE = {week: {closed: 0, accepted: 0}, month: {closed: 0, accepted: 0}, rows: []};
const GOALS = {reads: 0, acceptor: 0, owner: 0};
const a = computed(() => state.overview.acceptance || NONE);
const shares = computed(() => [[a.value.week, 'за неделю'], [a.value.month, 'за месяц']].flatMap(([s, period]) => [
  [s.closed ? `${s.accepted} из ${s.closed}` : '-', `принято ${period}`],
  [s.median_minutes == null ? '-' : span(s.median_minutes), `до твоего решения ${period}`],
]));
const goals = (found, period, g = found || GOALS) => [[g.reads, `Сима проверила сама ${period}`], [g.acceptor, `проверил приёмщик ${period}`], [g.owner, `по твоей кнопке ${period}`]];
const rows = computed(() => a.value.rows.filter(props.listed));
const verdict = r => r.verdict ? `приёмщик: ${r.verdict}` : WORDS.proposal.none;
const decision = r => r.accepted == null ? 'ждёт твоего решения' : r.accepted ? 'принят тобой' : 'отклонён тобой';
const times = r => [r.ready && `отчёт готов ${when(r.ready)}`, r.decided && `решение ${when(r.decided)}${r.reason ? `: ${r.reason}` : ''}`].filter(Boolean).join(' · ');
</script>

<template>
  <p class="s-hint">Закрытые отчёты исполнителей: сколько приняли и сколько обычно проходит от готового отчёта до твоего решения.</p>
  <STally :cells="shares" />
  <p class="s-hint">Принятые дела: чем подтверждено, что они сделаны.</p>
  <STally :cells="goals(a.goals_week, 'за неделю')" />
  <STally :cells="goals(a.goals_month, 'за месяц')" />
  <p v-if="!a.rows.length" class="s-hint">Готовых отчётов исполнителей пока не было.</p>
  <SRows v-if="rows.length">
    <SSetting v-for="r in rows" :key="r.slug">
      {{ r.title }} · {{ verdict(r) }} · {{ decision(r) }}
      <small v-if="times(r)">{{ times(r) }}</small>
      <small v-if="r.tests != null" class="foreign">{{ r.tests ? `Исполнитель правил тесты: ${r.tests}` : 'Исполнитель правил тесты.' }}</small>
      <small v-if="r.verdict && !r.checks" class="foreign">Приёмщик не сверился ни с одной системой.</small>
      <SMore v-if="r.text" label="Отчёт"><pre>{{ r.text }}</pre></SMore>
    </SSetting>
  </SRows>
</template>

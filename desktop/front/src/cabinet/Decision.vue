<script setup>
import SCard from '../components/SCard.vue';
import SMore from '../components/SMore.vue';
import Artifacts from './Artifacts.vue';
import Act from './Act.vue';
import {attemptTitle, held} from './words.js';

defineProps({a: Object, top: Object, report: Object});
</script>

<template>
  <SCard
    :title="attemptTitle(a)" :caption="`Дело: ${top.goal}`"
    :why="a.acceptable ? 'Отчёт сдан и ждёт решения. При «Отклонить» ветка с правкой удалится.' : 'Решения по итогу ещё нет. «Отклонить» закроет отчёт, ветка исполнителя удалится.'"
  >
    <small v-if="a.verdict">{{ a.verdict }}</small>
    <small v-if="a.tests != null" class="foreign">{{ a.tests ? `Исполнитель правил тесты: ${a.tests}.` : 'Исполнитель правил тесты.' }}</small>
    <small v-if="report && report.verdict && !report.checks" class="foreign">Приёмщик не сверился ни с одной системой.</small>
    <SMore v-if="report && report.text" label="Отчёт"><pre>{{ report.text }}</pre></SMore>
    <Artifacts v-if="(a.artifacts || []).length" :list="a.artifacts" />
    <SMore v-if="held(a)"><small>{{ held(a) }}</small></SMore>
    <template #actions>
      <Act v-if="a.acceptable" :act="{act: 'accept_attempt', id: a.id}" confirm>Принять</Act>
      <Act :act="{act: 'reject_attempt', id: a.id}" confirm>Отклонить</Act>
    </template>
  </SCard>
</template>

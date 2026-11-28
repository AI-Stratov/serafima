<script setup>
import {computed} from 'vue';
import SCard from '../components/SCard.vue';
import SFact from '../components/SFact.vue';
import Attempt from './Attempt.vue';
import Act from './Act.vue';
import {stateOf, stopped} from './words.js';
import WORDS from '../words.json';

const props = defineProps({c: Object});
const caption = computed(() => (props.c.holder === 'sima' ? stateOf(props.c) : `${stateOf(props.c)} · ведёт ${props.c.assignee || 'Сима'}`));
const buttons = computed(() => props.c.awaiting || !props.c.closed);
</script>

<template>
  <SCard :title="c.goal" :caption="caption" :foreign="c.foreign" :closed="c.closed">
    <small v-if="c.awaiting">Ждёт твоего подтверждения: по системам это не проверено.</small>
    <small v-if="stopped(c)">Сима остановила работу и ждёт твоего слова: «Да» в её вопросе или «продолжай» - продолжит, «Нет» - работа твоя.</small>
    <small v-if="c.accepted">Принято {{ c.accepted }}.</small>
    <SFact label="Готово, когда:">{{ c.done_when }}</SFact>
    <SFact v-if="!c.closed && !c.awaiting" label="Проверка:">{{ c.check_at }}</SFact>
    <SFact v-if="c.deadline" label="Срок:">{{ c.deadline }}</SFact>
    <SFact v-if="c.plan" label="План:">{{ c.plan }}</SFact>
    <small v-if="c.budget">Бюджет: {{ c.budget }}</small>
    <small v-if="c.foreign" class="foreign">Дело обновлено по тексту из внешних систем - стоит проверить.</small>
    <template v-if="c.facts.length">
      <small>Известно:</small>
      <ul><li v-for="(f, i) in c.facts" :key="i">{{ f }}</li></ul>
    </template>
    <small v-for="(s, i) in c.steps.slice(-5)" :key="i" :class="{foreign: !s.progress}">{{ s.at }} · {{ s.progress ? WORDS.step.progress : WORDS.step.still }}: {{ s.note }}</small>
    <template v-if="(c.children || []).length">
      <small>Попытки:</small>
      <div class="s-tree"><Attempt v-for="k in c.children" :key="k.id" :a="k" /></div>
    </template>
    <template v-if="buttons" #actions>
      <Act v-if="c.awaiting" :act="{act: 'accept_case', id: c.id}" confirm>Принять</Act>
      <Act v-if="c.awaiting" :act="{act: 'return_case', id: c.id}" confirm>Вернуть</Act>
      <Act v-if="!c.closed" :act="{act: 'close_case', id: c.id}" confirm>Закрыть</Act>
    </template>
  </SCard>
</template>

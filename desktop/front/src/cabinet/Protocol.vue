<script setup>
import {computed, ref, watch} from 'vue';
import SSetting from '../components/SSetting.vue';
import SField from '../components/SField.vue';
import SButton from '../components/SButton.vue';
import SToggle from '../components/SToggle.vue';
import {useCabinet} from './store.js';
import {hit} from './search.js';
import {when} from './words.js';

const props = defineProps({p: Object});
const {act} = useCabinet();
const WEEKLY = [['', 'в последний рабочий день'], ['пн', 'по понедельникам'], ['вт', 'по вторникам'], ['ср', 'по средам'], ['чт', 'по четвергам'], ['пт', 'по пятницам'], ['сб', 'по субботам'], ['вс', 'по воскресеньям'], ['off', 'не присылать']];
const notes = computed(() => [...(props.p.only || []), props.p.catch_up].filter(Boolean).join(' · '));
const times = computed(() => [props.p.last && `последний раз ${when(props.p.last)}`, props.p.next && `следующий ${when(props.p.next)}`].filter(Boolean).join(' · '));
const hours = ref('');
watch(() => props.p.value, v => { hours.value = v || ''; }, {immediate: true});
const tune = (knob, value) => act({act: 'tune_protocol', knob, value}, 'Нет связи с сервером, настройка не сохранена.');
</script>

<template>
  <SSetting :data-hit="hit.protocol(p)">
    {{ p.name }}
    <small>{{ p.on }} · {{ p.give }}: {{ p.deliver }}</small>
    <small v-if="notes">{{ notes }}</small>
    <small v-if="times">{{ times }}</small>
    <template #end>
      <form v-if="p.knob === 'digest'" class="s-inset" @submit.prevent="tune('digest', hours.trim())">
        <SField v-model="hours" placeholder="начало, середина, конец дня" aria-label="Часы" />
        <SButton type="submit">Сохранить</SButton>
      </form>
      <SField v-else-if="p.knob === 'weekly'" :options="WEEKLY" :model-value="p.value || ''" aria-label="День" @update:model-value="v => tune('weekly', v)" />
      <SToggle v-else-if="p.knob === 'morning'" :model-value="p.value !== 'off'" aria-label="Говорить утром" @update:model-value="on => tune('morning', on ? '' : 'off')" />
    </template>
  </SSetting>
</template>

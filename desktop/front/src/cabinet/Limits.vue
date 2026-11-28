<script setup>
import {computed, reactive, watch} from 'vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SField from '../components/SField.vue';
import SButton from '../components/SButton.vue';
import {useCabinet} from './store.js';
import {hit} from './search.js';

const props = defineProps({keys: Array});
const {state, act, flash} = useCabinet();
const rows = computed(() => (state.overview.limits || []).filter(l => props.keys.includes(l.key)));
const typed = reactive({});
const saved = {};
watch(() => rows.value.map(l => `${l.key}=${l.value}`).join(), () => rows.value.forEach(l => {
  if (saved[l.key] !== l.value) typed[l.key] = String(l.value);
  saved[l.key] = l.value;
}), {immediate: true});
const whose = l => l.key === 'merge_requests' ? `Сима сама только опускает, до ${l.ceiling} - твоим решением`
  : l.owner ? `выше ${l.ceiling} - твоим решением` : `Сима меняет сама до ${l.ceiling}`;

function put(l) {
  const value = Number(typed[l.key]);
  if (!Number.isInteger(value) || value < 1) return flash('Нужно целое число, хотя бы 1.', true);
  act({act: 'set_limit', key: l.key, value}, 'Нет связи с сервером, значение не изменено.');
}
</script>

<template>
  <template v-if="rows.length">
    <SRows>
      <SSetting v-for="l in rows" :key="l.key" :data-hit="hit.limit(l)">
        {{ l.title }}: {{ l.value }}
        <small>{{ whose(l) }}</small>
        <small v-if="l.last">{{ l.last }}</small>
        <template #end>
          <form class="s-inset s-schedule" @submit.prevent="put(l)">
            <SField v-model="typed[l.key]" type="number" min="1" :aria-label="l.title" />
            <SButton type="submit">Поставить</SButton>
          </form>
        </template>
      </SSetting>
    </SRows>
    <p class="s-hint">Можно и словами: «пиши мне реже», «верни как было».</p>
  </template>
</template>

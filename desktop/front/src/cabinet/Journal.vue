<script setup>
import {computed} from 'vue';
import SGroup from '../components/SGroup.vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SButton from '../components/SButton.vue';
import SMore from '../components/SMore.vue';
import SFind from '../components/SFind.vue';
import {PAGE, useCabinet} from './store.js';
import {hit} from './search.js';
import {DAYS, clock, day, deed, failed} from './words.js';

const {state} = useCabinet();
const q = computed(() => state.entries.trim().toLowerCase());
const all = computed(() => [...state.overview.journal].reverse());
const said = j => [deed(j), j.occasion, j.detail, j.result].join('\n').toLowerCase();
const shown = computed(() => (q.value ? all.value.filter(j => said(j).includes(q.value)) : all.value.slice(0, state.shown.journal)));
const days = computed(() => DAYS.map(([key, title]) => [title, shown.value.filter(j => day(j.at) === key)]));
const more = computed(() => !q.value && all.value.length > state.shown.journal);
</script>

<template>
  <p v-if="!all.length" class="s-hint">Журнал пуст: здесь будет всё, что Сима сделала, и по какому поводу.</p>
  <template v-else>
    <SFind v-model="state.entries" class="s-find-in" placeholder="Слова из записи" label="Поиск по журналу" />
    <SGroup v-for="[d, rows] in days" :key="d" :title="d" data-part>
      <SRows v-if="rows.length">
        <SSetting v-for="j in rows" :key="hit.entry(j)" :data-hit="hit.entry(j)" :value="clock(j.at)">
          <span :class="{warn: failed(j)}">{{ deed(j) }}</span>
          <small v-if="j.occasion">{{ j.occasion }}</small>
          <SMore v-if="j.detail || j.result || j.args">
            <pre v-if="j.detail">{{ j.detail }}</pre>
            <small v-if="j.result">Итог: {{ j.result }}</small>
            <small>{{ j.key }}: {{ j.args }}</small>
          </SMore>
        </SSetting>
      </SRows>
      <p v-else class="s-hint">{{ q ? 'За этот день ничего не нашла.' : 'Записей нет.' }}</p>
    </SGroup>
    <div v-if="more" class="s-list-foot"><SButton @click="state.shown.journal += PAGE">Показать ещё</SButton></div>
  </template>
</template>

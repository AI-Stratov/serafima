<script setup>
import {computed, onBeforeUnmount, watch} from 'vue';
import SGroup from '../components/SGroup.vue';
import SButton from '../components/SButton.vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SCard from '../components/SCard.vue';
import SEmpty from '../components/SEmpty.vue';
import SFind from '../components/SFind.vue';
import Act from './Act.vue';
import {PAGE, useCabinet} from './store.js';
import {hit} from './search.js';
import WORDS from '../words.json';

const {state, search} = useCabinet();
const typed = computed({get: () => state.draft ?? state.query, set: v => { state.draft = v; }});
const note = n =>
  (n.foreign ? `чужое · ${n.at}` : `${n.at} · ${n.source}`) +
  (n.retracted ? ' · отменена' : n.until ? ` · до ${n.until}` : '');
const asked = computed(() => !!state.query.trim());
const notes = computed(() => (asked.value ? state.notes : state.notes.slice(0, state.shown.notes)));
const more = computed(() => !asked.value && state.notes.length > state.shown.notes);
const overview = computed(() => state.overview || {});
const pairs = computed(() => overview.value.mixed_pairs || []);
const foreign = computed(() => overview.value.foreign_notes || []);
const keep = p => (p[0].at > p[1].at ? WORDS.decision.keep_new : WORDS.decision.keep_old);

let timer;
watch(() => state.draft, v => {
  clearTimeout(timer);
  if (v != null) timer = setTimeout(() => search(v), 300);
});
onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <SGroup v-if="pairs.length || foreign.length" title="На решение" data-part>
    <SRows>
      <SSetting v-for="p in pairs" :key="p[0].id + ':' + p[1].id" :data-hit="hit.note(p[1])">
        <p class="s-prose">{{ p[0].text }}</p>
        <p class="s-prose">{{ p[1].text }}</p>
        <small>{{ note(p[0]) }}</small>
        <small class="foreign">{{ note(p[1]) }}</small>
        <template #end>
          <Act :act="{act: 'keep_note', keep: p[0].id, hide: p[1].id}" link>{{ keep(p) }}</Act>
        </template>
      </SSetting>
      <SSetting v-for="n in foreign" :key="n.id" :data-hit="hit.note(n)">
        {{ n.text }}
        <small class="foreign">{{ note(n) }}</small>
        <template #end>
          <Act :act="{act: 'own_note', id: n.id}" link>{{ WORDS.decision.own }}</Act>
          <Act :act="{act: 'forget', id: n.id}" link confirm>Забыть</Act>
        </template>
      </SSetting>
    </SRows>
  </SGroup>
  <SGroup title="Заметки" data-part>
    <form class="s-memory" @submit.prevent="search(typed)">
      <SFind v-model="typed" placeholder="Слова из заметки" label="Поиск по памяти" />
    </form>
    <SEmpty v-if="!state.notes.length" :title="asked ? 'Ничего не нашла' : 'Долгая память пуста'">{{ asked ? 'Попробуй другое слово.' : '' }}</SEmpty>
    <SRows v-else>
      <SSetting v-for="n in notes" :key="n.id" :data-hit="hit.note(n)">
        {{ n.text }}
        <small :class="{foreign: n.foreign}">{{ note(n) }}</small>
        <template #end>
          <Act v-if="!n.retracted" :act="{act: 'retract_note', id: n.id}" link confirm>Отменить</Act>
          <Act :act="{act: 'forget', id: n.id}" link confirm>Забыть</Act>
        </template>
      </SSetting>
    </SRows>
    <div v-if="more" class="s-list-foot"><SButton @click="state.shown.notes += PAGE">Показать ещё</SButton></div>
  </SGroup>
  <SGroup title="О тебе" data-part>
    <SCard :data-hit="hit.profile()"><p class="s-prose">{{ state.overview.profile || 'Профиль пуст.' }}</p></SCard>
    <p class="s-hint">Профиль правится разговором: «зови меня…», «я теперь в команде…».</p>
  </SGroup>
</template>

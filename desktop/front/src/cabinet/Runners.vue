<script setup>
import SCard from '../components/SCard.vue';
import Act from './Act.vue';
import {useCabinet} from './store.js';
import WORDS from '../words.json';

const {state} = useCabinet();
</script>

<template>
  <p v-if="!(state.overview.runners || []).length" class="s-hint">Раннеров нет.</p>
  <SCard
    v-for="r in state.overview.runners || []" :key="r.host" :title="r.host"
    :caption="`${r.online ? 'На связи' : `Не на связи с ${r.seen}`} · попыток в работе: ${r.works}`"
  >
    <div v-if="!r.executors.length">Исполнителей нет.</div>
    <div v-for="e in r.executors" :key="e.name">{{ e.name }}: {{ e.kinds.length ? e.kinds.join(', ') : WORDS.executor.any }}, до {{ e.parallel }} разом</div>
    <small v-if="r.forgets">Если не выйдет на связь, Сима забудет его {{ r.forgets }}.</small>
    <template v-if="!r.online" #actions><Act :act="{act: 'forget_runner', host: r.host}" confirm>Забыть</Act></template>
  </SCard>
  <p class="s-hint">Раннер - программа на компьютере, через которую исполнители берут задания Симы. Пока раннер не на связи, попытки для его исполнителей ждут его. «Забыть» убирает раннер сразу: Сима перестанет ставить задания его исполнителям, а попытки, которые их ждут, предложит переставить другому исполнителю. Если другой раннер на связи называет эти попытки своими, например тот же компьютер под новым именем, их продолжит он. Если других исполнителей нет, попытки подождут нового раннера.</p>
</template>

<script setup>
import {computed} from 'vue';
import SGroup from '../components/SGroup.vue';
import SCard from '../components/SCard.vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SField from '../components/SField.vue';
import SToggle from '../components/SToggle.vue';
import SSegment from '../components/SSegment.vue';
import SEmpty from '../components/SEmpty.vue';
import {useCabinet} from './store.js';
import {hit} from './search.js';

const {state, saveMic} = useCabinet();
const b = computed(() => state.overview.body);
const microphones = computed(() => {
  const {mic, devices} = state.voice;
  const known = mic.device && !devices.includes(mic.device) ? [[mic.device, `${mic.device} - не подключён`]] : [];
  return [['', 'Как в системе'], ...devices.map(d => [d, d]), ...known];
});
</script>

<template>
  <SEmpty v-if="!b">Сервер пока не рассказывает о роботе.</SEmpty>
  <template v-else>
    <SGroup title="Связь и голос" data-part>
      <SCard :title="b.link" :caption="b.voice">
        <div v-for="(r, i) in b.rules" :key="i">{{ r }}</div>
      </SCard>
    </SGroup>
    <SGroup title="Реплики" data-part>
      <SCard :title="b.source">
        <template v-for="(c, i) in b.cues" :key="i">
          <small>{{ c.title }}</small>
          <div v-for="(l, j) in c.lines" :key="j">{{ l }}</div>
        </template>
      </SCard>
      <p class="s-hint">Голос, молчание и реплики меняются словами: «помолчи до 18», «говори только днём», «предложи реплики на утро».</p>
    </SGroup>
    <SGroup v-if="state.hears" title="Голос с мака" data-part>
      <SRows>
        <SSetting :data-hit="hit.voice('Голос с мака')" caption="Значок микрофона в поле ввода; то же меню - правым кликом по нему.">Голос с мака</SSetting>
        <template v-if="state.voice">
          <SSetting :data-hit="hit.voice('Микрофон')">
            Микрофон
            <template #end><SField :options="microphones" :model-value="state.voice.mic.device || ''" aria-label="Микрофон" @update:model-value="v => saveMic({device: v || null})" /></template>
          </SSetting>
          <SSetting :data-hit="hit.voice('Язык')">
            Язык
            <template #end><SSegment :options="[['auto', 'Авто'], ['ru', 'Русский']]" :model-value="state.voice.mic.language" aria-label="Язык" @update:model-value="v => saveMic({language: v})" /></template>
          </SSetting>
          <SSetting :data-hit="hit.voice('Держать для записи')">
            Держать для записи
            <template #end><SToggle :model-value="state.voice.mic.hold" aria-label="Держать для записи" @update:model-value="on => saveMic({hold: on})" /></template>
          </SSetting>
        </template>
      </SRows>
    </SGroup>
  </template>
</template>

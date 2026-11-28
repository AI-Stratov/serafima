<script setup>
import {ref} from 'vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SButton from '../components/SButton.vue';
import SField from '../components/SField.vue';
import Act from './Act.vue';
import {useCabinet} from './store.js';

const {state, act} = useCabinet();
const reason = ref('');
</script>

<template>
  <p class="s-hint">Разведку и проверку гипотезы по рабочему Сима ставит сама, без кнопки, и пишет о них строкой в сводку. Прототип, правку и личное - только по твоей кнопке. Пауза останавливает то, что Сима начинает сама; наблюдение, критичное, напоминания, проверки открытых дел и твои просьбы идут как обычно.</p>
  <SRows>
    <SSetting v-if="state.overview.pause" :caption="`${state.overview.pause.by}: ${state.overview.pause.reason}`">
      На паузе с {{ state.overview.pause.since }}
      <template #end><Act :act="{act: 'resume'}">Снять паузу</Act></template>
    </SSetting>
    <SSetting v-else>
      Инициатива идёт
      <template #end>
        <form class="s-inset" @submit.prevent="act({act: 'pause', reason: reason.trim()}, 'Нет связи с сервером, пауза не поставлена.')">
          <SField v-model="reason" placeholder="Почему пауза, можно пусто" aria-label="Почему пауза" />
          <SButton type="submit">Пауза</SButton>
        </form>
      </template>
    </SSetting>
  </SRows>
</template>

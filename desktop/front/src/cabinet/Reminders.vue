<script setup>
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import Act from './Act.vue';
import {useCabinet} from './store.js';
import {hit} from './search.js';

const {state} = useCabinet();
</script>

<template>
  <p v-if="!(state.overview.reminders || []).length" class="s-hint">Напоминаний нет.</p>
  <SRows v-else>
    <SSetting v-for="r in state.overview.reminders" :key="r.id" :data-hit="hit.reminder(r)" :caption="r.at">
      {{ r.note }}
      <template #end><Act :act="{act: 'cancel_reminder', id: r.id}" link confirm>Снять</Act></template>
    </SSetting>
  </SRows>
</template>

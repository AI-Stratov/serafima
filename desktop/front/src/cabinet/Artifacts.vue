<script setup>
import SButton from '../components/SButton.vue';
import {useCabinet} from './store.js';

defineProps({list: Array});
const {open} = useCabinet();
</script>

<template>
  <div class="s-row">
    <template v-for="(a, i) in list" :key="i">
      <SButton v-if="a.url" link @click="open(a.url)">{{ a.what }}</SButton>
      <small v-else>{{ a.what }}</small>
    </template>
  </div>
</template>

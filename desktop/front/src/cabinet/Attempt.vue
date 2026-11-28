<script setup>
import SMore from '../components/SMore.vue';
import Artifacts from './Artifacts.vue';
import {attemptTitle, held} from './words.js';

defineProps({a: Object});
</script>

<template>
  <div class="s-attempt">
    <div>{{ attemptTitle(a) }}</div>
    <small v-if="a.verdict">{{ a.verdict }}</small>
    <small v-if="a.progress">Ход {{ a.progress }}</small>
    <small v-if="a.undecided">Ждёт твоего решения - выше, в «Ждут тебя».</small>
    <Artifacts v-if="(a.artifacts || []).length" :list="a.artifacts" />
    <SMore v-if="held(a)"><small>{{ held(a) }}</small></SMore>
    <Attempt v-for="k in a.children || []" :key="k.id" :a="k" />
  </div>
</template>

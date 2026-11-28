<script setup lang="ts">

import SField from '../../components/SField.vue';

defineProps({options: {type: Array, default: undefined}, search: {type: Boolean, default: false}});
const model = defineModel<unknown>({required: true});
</script>

<template>
  <SField v-model="model" :options="options" :search="search" />
</template>

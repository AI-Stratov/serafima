<script setup lang="ts">

import SButton from '../../components/SButton.vue';

defineProps({primary: {type: Boolean, default: false}, disabled: {type: Boolean, default: false}, confirm: {type: Boolean, default: false}});
const emit = defineEmits<{activate: []}>();
</script>

<template>
  <SButton :primary="primary" :disabled="disabled" :confirm="confirm" @click="emit('activate')"><slot /></SButton>
</template>

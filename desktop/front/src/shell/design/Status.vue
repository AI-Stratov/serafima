<script setup lang="ts">

import SNotice from '../../components/SNotice.vue';

defineProps({bad: {type: Boolean, default: false}});
</script>

<template>
  <SNotice :bad="bad"><slot /></SNotice>
</template>

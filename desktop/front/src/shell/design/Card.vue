<script setup lang="ts">

import SCard from '../../components/SCard.vue';

defineProps({title: {type: String, default: ''}, caption: {type: String, default: ''}});
</script>

<template>
  <SCard :title="title || undefined" :caption="caption || undefined"><slot /></SCard>
</template>

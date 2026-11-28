<script setup>
defineProps({title: String});
</script>

<template>
  <div class="s-empty"><b v-if="title">{{ title }}</b><slot /></div>
</template>

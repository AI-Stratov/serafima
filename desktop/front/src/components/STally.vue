<script setup>
defineProps({cells: Array});
</script>

<template>
  <div class="s-tally s-glass">
    <div v-for="([value, label], i) in cells" :key="i"><strong>{{ value }}</strong>{{ label }}</div>
  </div>
</template>

<script setup>
defineProps({why: String});
</script>

<template>
  <div class="s-buttons">
    <span v-if="why" class="why">{{ why }}</span>
    <slot />
  </div>
</template>

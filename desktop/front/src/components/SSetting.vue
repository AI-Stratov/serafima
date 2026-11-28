<script setup>
defineProps({caption: String, value: String});
</script>

<template>
  <div class="item">
    <div class="grow"><slot /><small v-if="caption">{{ caption }}</small></div>
    <span v-if="value" class="value">{{ value }}</span>
    <slot name="end" />
  </div>
</template>

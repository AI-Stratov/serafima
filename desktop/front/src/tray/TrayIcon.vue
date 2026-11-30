<script setup lang="ts">
defineProps<{name: 'mic' | 'close'}>();
</script>

<template>
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
    <path v-if="name === 'close'" d="m4 4 8 8m0-8-8 8" />
    <g v-else>
      <rect x="6" y="1.5" width="4" height="8" rx="2"/>
      <path d="M3.5 7.5a4.5 4.5 0 0 0 9 0M8 12v2.5m-2.5 0h5"/>
    </g>
  </svg>
</template>

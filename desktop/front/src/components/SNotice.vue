<script setup>
defineProps({bad: Boolean});
</script>

<template>
  <p class="s-notice s-glass" :class="{bad}" :role="bad ? 'alert' : 'status'"><slot /></p>
</template>

<script setup>
defineProps({label: String});
</script>

<template>
  <p class="done-when"><span>{{ label }}</span> <slot /></p>
</template>

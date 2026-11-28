<script setup>
defineProps({label: {type: String, default: 'Подробнее'}});
</script>

<template>
  <details class="s-more">
    <summary><svg class="chev" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 4l5 4-5 4z" fill="currentColor" /></svg>{{ label }}</summary>
    <slot />
  </details>
</template>

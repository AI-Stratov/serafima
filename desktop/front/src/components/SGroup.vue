<script setup>
defineProps({title: String, fold: Boolean});
const open = defineModel('open', {type: Boolean, default: false});
</script>

<template>
  <details v-if="fold" :open="open" @toggle="open = $event.target.open">
    <summary class="s-group-title"><svg class="chev" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 4l5 4-5 4z" fill="currentColor" /></svg>{{ title }}</summary>
    <slot />
  </details>
  <section v-else>
    <div class="s-group-title">{{ title }}</div>
    <slot />
  </section>
</template>

<script setup>
import SButtons from './SButtons.vue';

defineProps({
  title: String,
  caption: String,
  foreign: Boolean,
  closed: Boolean,
  why: String,
});
</script>

<template>
  <div class="s-card s-glass" :class="{closed}">
    <div v-if="title || caption" class="head">
      <b>{{ title }}</b>
      <small v-if="caption" :class="{foreign}">{{ caption }}</small>
    </div>
    <slot />
    <SButtons v-if="$slots.actions" :why="why"><slot name="actions" /></SButtons>
  </div>
</template>

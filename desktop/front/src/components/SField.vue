<script setup>
defineProps({
  options: Array,
  search: Boolean,
});
const model = defineModel();
</script>

<template>
  <select v-if="options" v-model="model" class="s-field">
    <option v-for="[value, label] in options" :key="value" :value="value">{{ label }}</option>
  </select>
  <input v-else v-model="model" class="s-field" :class="{search}" :type="search ? 'search' : undefined">
</template>

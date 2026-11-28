<script setup>
import SIcon from './SIcon.vue';
import SButton from './SButton.vue';

defineProps({label: String, placeholder: String, controls: String, expanded: Boolean, active: String});
const model = defineModel({type: String, default: ''});
const emit = defineEmits(['enter', 'move']);
</script>

<template>
  <label class="s-find s-field search">
    <SIcon name="search" />
    <input
      v-model="model" type="search" :placeholder="placeholder" :aria-label="label"
      :role="controls ? 'combobox' : undefined" :aria-autocomplete="controls ? 'list' : undefined" :aria-controls="controls || undefined"
      :aria-expanded="controls ? String(expanded) : undefined" :aria-activedescendant="controls && active ? active : undefined"
      @keydown.esc="model = ''" @keydown.enter="emit('enter')" @keydown.down.prevent="emit('move', 1)" @keydown.up.prevent="emit('move', -1)"
    >
    <SButton v-if="model" icon class="clear" aria-label="Очистить поиск" @click="model = ''"><SIcon name="close" /></SButton>
  </label>
</template>

<script setup>
import {ref, onBeforeUnmount} from 'vue';

const props = defineProps({
  primary: Boolean,
  icon: Boolean,
  link: Boolean,
  confirm: Boolean,
  disabled: Boolean,
  type: {type: String, default: 'button'},
});
const emit = defineEmits(['click']);
const armed = ref(false);
let timer;

function press(event) {
  if (props.confirm && !armed.value) {
    armed.value = true;
    timer = setTimeout(() => { armed.value = false; }, 3000);
    return;
  }
  clearTimeout(timer);
  armed.value = false;
  emit('click', event);
}

onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <button :type="type" class="s-btn" :class="{primary, icon, link}" :disabled="disabled" @click="press">
    <template v-if="armed">Точно?</template>
    <slot v-else />
  </button>
</template>

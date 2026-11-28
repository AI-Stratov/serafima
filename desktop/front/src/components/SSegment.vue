<script setup>
import {computed, ref} from 'vue';

const props = defineProps({options: Array});
const model = defineModel();
const group = ref(null);
const current = computed(() => Math.max(0, props.options.findIndex(([value]) => value === model.value)));


function step(d) {
  const n = props.options.length;
  const i = (current.value + d + n) % n;
  model.value = props.options[i][0];
  group.value.children[i].focus();
}
</script>

<template>
  <div
    ref="group" class="s-segment" role="radiogroup"
    @keydown.right.prevent="step(1)" @keydown.down.prevent="step(1)" @keydown.left.prevent="step(-1)" @keydown.up.prevent="step(-1)"
  >
    <button
      v-for="([value, label], i) in options" :key="value" type="button" role="radio" :class="{on: value === model}"
      :aria-checked="String(value === model)" :tabindex="i === current ? 0 : -1" @click="model = value"
    >{{ label }}</button>
  </div>
</template>

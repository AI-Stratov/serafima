<script setup>
import {ref, watch} from 'vue';

const props = defineProps({
  options: {type: Array, default: () => []},

  texts: {type: Array, default: () => []},

  answered: Boolean,
});
const emit = defineEmits(['pick']);
const at = ref(0);
const rows = ref([]);
watch(() => props.options, () => { at.value = 0; });

function pick(i) {
  if (!props.answered) emit('pick', i);
}

function key(e, i) {
  const n = props.options.length;
  const to = {ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: n - 1}[e.key];
  if (to !== undefined) {
    e.preventDefault();
    at.value = (to + n) % n;
    rows.value[at.value].focus();
  } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
    e.preventDefault();
    pick(0);
  } else if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault();
    pick(i);
  }
}
</script>

<template>
  <div class="s-choices" role="listbox" aria-label="Варианты ответа" aria-orientation="horizontal">
    <button
      v-for="(option, i) in options" :key="i" ref="rows" type="button" role="option" class="s-btn" :class="{primary: i === 0}"
      :tabindex="i === at ? 0 : -1" :aria-selected="String(i === at)" :aria-disabled="String(answered)" :title="texts[i] || option"
      @click="pick(i)" @keydown="key($event, i)" @focus="at = i"
    >
      <span class="label">{{ option }}</span><kbd v-if="i === 0" aria-hidden="true">⌘↩</kbd>
    </button>
  </div>
</template>

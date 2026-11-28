<script setup>
import {computed, ref} from 'vue';
import SButton from './SButton.vue';
import SButtons from './SButtons.vue';
import SChoices from './SChoices.vue';

const props = defineProps({
  lead: String,
  text: String,

  summary: String,
  options: {type: Array, default: () => []},
  texts: {type: Array, default: () => []},
  more: Number,
  why: String,

  open: Boolean,

  goal: String,

  foreign: String,
  answered: Boolean,

  closable: Boolean,
});
defineEmits(['next', 'pick', 'close']);
const goalOpen = ref(false);

const head = computed(() => (props.lead ? '' : props.text.split('\n')[0]));
const tail = computed(() => (props.lead ? props.text : props.text.slice(head.value.length)));
</script>

<template>
  <section class="s-ask" aria-label="Вопрос">
    <button v-if="goal" type="button" class="goal" :aria-expanded="String(goalOpen)" @click="goalOpen = !goalOpen">Цель: {{ goal }}</button>
    <div class="head">
      <div class="main">
        <p v-if="summary" class="summary">{{ summary }}</p>
        <p class="text" :class="{open}"><b v-if="lead">{{ lead }}</b><template v-else>{{ head }}</template><span v-if="foreign" class="foreign">{{ '\n' }}<svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 1.8h5l3 3v9.4H4z" /><path d="M9 1.8v3h3M6.2 8.5h3.6M6.2 11h3.6" /></svg> {{ foreign }}</span>{{ lead ? ' ' : '' }}{{ tail }}</p>
      </div>
      <SButton v-if="more" link @click="$emit('next')">ещё {{ more }}</SButton>
      <SButton v-if="closable" icon class="close" aria-label="Закрыть" title="Закрыть и ответить словами" @click="$emit('close')">
        <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" /></svg>
      </SButton>
    </div>
    <slot name="after" />
    <SChoices v-if="options.length" :options="options" :texts="texts" :answered="answered" @pick="i => $emit('pick', i)" />
    <SButtons v-if="$slots.default" :why="why"><slot /></SButtons>
  </section>
</template>

<style scoped>
.text{white-space:pre-wrap}
.text.open{display:block;-webkit-line-clamp:unset}
.text .foreign{display:inline;font-size:12px;color:var(--muted)}
.text .foreign .s-ico{display:inline-block;width:12px;height:12px;margin-right:var(--space-4);vertical-align:-1px;color:var(--foreign)}
</style>

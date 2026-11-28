<script setup>
import {computed, nextTick, ref, watch} from 'vue';
import SQuestion from '../components/SQuestion.vue';
import SOffer from '../components/SOffer.vue';
import SButton from '../components/SButton.vue';
import {BUTTONS, LETTERS, usePanel} from './store.js';

const {state, nextAsk, choose, pick, dismiss, tune} = usePanel();
const ask = computed(() => state.asks[state.askAt]);

const parts = computed(() => {
  let {text, options = [], note = '', summary} = ask.value;
  const lines = text.split('\n');
  const at = note ? lines.indexOf(note) : -1;
  if (at >= 0) text = [...lines.slice(0, at), ...lines.slice(at + 1)].join('\n');
  if (at < 0) note = '';
  const tail = options.map((o, i) => `\n${LETTERS[i]} - ${o}`).join('');
  if (tail && text.endsWith(tail)) text = text.slice(0, -tail.length);
  if (summary && text.startsWith(`${summary}\n`)) text = text.slice(summary.length + 1);
  return {text, note};
});
const text = computed(() => parts.value.text);
const goal = computed(() => state.goals.find(g => g.id === ask.value.goal)?.text);

const lines = computed(() => (ask.value.summary ? ['', ...text.value.split('\n')] : text.value.split('\n')));
const answered = computed(() => state.chosen.has(ask.value.id));

const closable = computed(() => ask.value.boundary === false && !!ask.value.options?.length);

const buttons = computed(() => (ask.value.boundary === false ? [] : BUTTONS[ask.value.kind] || []));
const rest = computed(() => {
  if (lines.value.length < 2) return '';
  const tail = lines.value.slice(1).join('\n');
  return lines.value[0] ? `\n${tail}` : tail;
});
const card = ref(null);
const long = ref(false);
const open = ref(false);
const whole = ref(false);

const full = computed(() => [parts.value.text, ask.value.whole].filter(Boolean).join('\n\n'));


watch(() => ask.value.id, async () => {
  open.value = false;
  whole.value = false;
  long.value = false;
  await nextTick();
  const text = card.value.$el.querySelector('.text');
  long.value = !!text && text.scrollHeight > text.clientHeight + 2;
}, {immediate: true, flush: 'post'});
</script>

<template>
  <SOffer
    v-if="ask.offer" ref="card" :title="ask.offer.title" :why="ask.offer.why" :options="ask.options" :texts="ask.texts" :more="state.asks.length - 1" :foreign="parts.note" :answered="answered"
    @start="choose(ask, 'approve')" @later="choose(ask, 'deny')" @tune="tune(ask)" @pick="i => pick(ask, i)" @next="nextAsk"
  >
    <div class="toggles">
      <SButton link @click="whole = !whole">{{ whole ? 'Свернуть текст' : 'Весь текст' }}</SButton>
    </div>
    <pre v-if="whole" class="whole">{{ full }}</pre>
  </SOffer>
  <SQuestion
    v-else ref="card" :lead="lines[0]" :text="rest" :summary="ask.summary" :options="ask.options" :texts="ask.texts" :more="state.asks.length - 1" :open="open || !!ask.warned" :goal="goal" :foreign="parts.note"
    :answered="answered" :closable="closable" @next="nextAsk" @pick="i => pick(ask, i)" @close="dismiss(ask)"
  >
    <template v-if="long || ask.whole" #after>
      <div class="toggles">
        <SButton v-if="long" link @click="open = !open">{{ open ? 'Свернуть' : 'Показать целиком' }}</SButton>
        <SButton v-if="ask.whole" link @click="whole = !whole">{{ whole ? 'Свернуть текст' : 'Весь текст' }}</SButton>
      </div>
      <pre v-if="whole" class="whole">{{ ask.whole }}</pre>
    </template>
    <template v-if="buttons.length" #default>
      <SButton v-for="[choice, label, primary] in buttons" :key="choice" :primary="primary" :disabled="state.chosen.has(ask.id)" @click="choose(ask, choice)">{{ label }}</SButton>
    </template>
  </SQuestion>
</template>

<style scoped>
.s-ask{max-height:50vh;overflow-y:auto}
.toggles{display:flex;flex-wrap:wrap;gap:var(--space-8);margin:calc(-1 * var(--space-8)) 0 0 calc(-1 * var(--space-4))}
.whole{margin:0;padding:var(--space-8) var(--space-12);max-height:14em;overflow-y:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 var(--font-mono);color:var(--muted);border-radius:var(--radius-12);background:var(--line)}
</style>

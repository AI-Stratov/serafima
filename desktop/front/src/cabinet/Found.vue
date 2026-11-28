<script setup>
import {computed, ref, watch} from 'vue';
import SIcon from '../components/SIcon.vue';
import {PARTS, SECTIONS, useCabinet} from './store.js';
import {find} from './search.js';

const {state, reveal} = useCabinet();
const q = computed(() => state.find.trim());
const results = computed(() => find(q.value, {overview: state.overview, notes: state.found, hears: state.hears, sections: SECTIONS, parts: PARTS}));
const section = id => SECTIONS.find(([s]) => s === id);

function lines(r) {
  const [, title, icon] = section(r.section);
  if (!r.kind) return {icon, title: r.part ? title : r.text, path: r.part || ''};
  return {icon, title: r.text, path: `${r.kind} · ${title} › ${r.part}${r.at ? `, ${r.at}` : ''}`};
}

function pieces(text) {
  const i = text.toLowerCase().indexOf(q.value.toLowerCase());
  if (i < 0) return [text, '', ''];
  const from = Math.max(0, i - 30);
  return [`${from ? '…' : ''}${text.slice(from, i)}`, text.slice(i, i + q.value.length), text.slice(i + q.value.length)];
}

const props = defineProps({id: String});
const at = ref(0);
watch(results, () => { at.value = 0; });
const option = i => `${props.id}-${i}`;
const active = computed(() => (results.value.length ? option(at.value) : ''));

function move(d) {
  const n = results.value.length;
  if (n) at.value = (at.value + d + n) % n;
  document.getElementById(active.value)?.scrollIntoView({block: 'nearest'});
}

defineExpose({active, move, open: () => results.value[at.value] && reveal(results.value[at.value])});
</script>

<template>
  <div :id="id" class="s-pop s-found" role="listbox" aria-label="Найдено">
    <div
      v-for="(r, i) in results" :id="option(i)" :key="`${r.section}|${r.part}|${r.id}|${r.text}`" role="option" class="hit"
      :class="{active: i === at}" :aria-selected="String(i === at)" @pointerdown.prevent @click="reveal(r)" @pointermove="at = i"
    >
      <SIcon :name="lines(r).icon" />
      <span class="text">
        <span class="title"><template v-for="(piece, i) in pieces(lines(r).title)" :key="i"><mark v-if="i === 1 && piece">{{ piece }}</mark><template v-else>{{ piece }}</template></template></span>
        <small v-if="lines(r).path" class="path"><template v-for="(piece, i) in pieces(lines(r).path)" :key="i"><mark v-if="i === 1 && piece && !r.kind">{{ piece }}</mark><template v-else>{{ piece }}</template></template></small>
      </span>
    </div>
    <p v-if="!results.length" class="none">Ничего не нашла</p>
  </div>
</template>

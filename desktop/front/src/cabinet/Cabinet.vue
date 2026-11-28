<script setup>
import {computed, onBeforeUnmount, onMounted, provide, ref, watch} from 'vue';
import SNav from '../components/SNav.vue';
import SNotice from '../components/SNotice.vue';
import SEmpty from '../components/SEmpty.vue';
import {GROUPS, SECTIONS, createCabinet} from './store.js';
import Cases from './Cases.vue';
import Journal from './Journal.vue';
import Attention from './Attention.vue';
import Trust from './Trust.vue';
import Knowledge from './Knowledge.vue';
import Skills from './Skills.vue';
import Body from './Body.vue';
import Sima from './Sima.vue';
import Found from './Found.vue';

const props = defineProps({connect: Function, tauri: Object});
const cabinet = createCabinet(props);
provide(cabinet.key, cabinet);
defineExpose({handle: cabinet.handle, state: cabinet.state});
const {state} = cabinet;

const VIEWS = {cases: Cases, journal: Journal, attention: Attention, trust: Trust, knowledge: Knowledge, skills: Skills, body: Body, sima: Sima};
const title = computed(() => SECTIONS.find(([id]) => id === state.section)[1]);
const searching = computed(() => !!state.find.trim());

const main = ref(null);
const found = ref(null);
const parts = ref([]);
const part = ref('');
let target = null;
const unlit = new Map();
const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

const blocks = () => (main.value ? [...main.value.querySelectorAll(':scope > [data-part]')] : []);
const head = el => el.querySelector('.s-group-title');
const label = el => head(el).textContent.trim();
const offset = el => el.getBoundingClientRect().top - main.value.getBoundingClientRect().top + main.value.scrollTop;

function collect() {
  const found = blocks().map(label);
  if (found.join('\n') !== parts.value.join('\n')) parts.value = found;
  if (!found.includes(part.value)) part.value = found[0] || '';
}


function spy() {
  const m = main.value;
  if (!m) return;
  if (target) {
    if (Math.abs(m.scrollTop - target.top) <= 1 || Date.now() > target.until) target = null;
    return;
  }
  const list = blocks();
  if (!list.length) return;
  let now = list[0];
  for (const el of list) if (offset(head(el)) <= m.scrollTop + 64) now = el;
  if (m.scrollTop + m.clientHeight >= m.scrollHeight - 2) now = list.at(-1);
  part.value = label(now);
}

function jump(name, smooth = true) {
  const m = main.value;
  const list = blocks();
  const el = list.find(b => label(b) === name);
  if (!el) return;
  part.value = name;
  const top = el === list[0] ? 0 : Math.max(0, Math.min(offset(head(el)) - 8, m.scrollHeight - m.clientHeight));
  target = {top, until: Date.now() + 1000};
  m.scrollTo({top, behavior: smooth && !calm() ? 'smooth' : 'auto'});
}


function light() {
  const l = state.lit;
  if (!l || !main.value || searching.value) return;
  if (!l.id) {
    state.lit = null;
    const block = l.part && blocks().find(b => label(b) === l.part);
    if (!block) return;
    jump(l.part, false);
    glow(head(block));
    return;
  }
  const el = main.value.querySelector(`[data-hit="${CSS.escape(l.id)}"]`);
  if (!el) return;
  state.lit = null;
  for (let d = el.closest('details:not([open])'); d; d = d.closest('details:not([open])')) d.open = true;
  const m = main.value;
  target = {top: Math.max(0, Math.min(offset(el) - m.clientHeight / 3, m.scrollHeight - m.clientHeight)), until: Date.now() + 200};
  m.scrollTop = target.top;
  const name = blocks().find(b => b.contains(el));
  if (name) part.value = label(name);
  glow(el);
}


function glow(el) {
  el.classList.add('s-lit');
  if (!el.hasAttribute('tabindex')) el.tabIndex = -1;
  el.focus({preventScroll: true});
  clearTimeout(unlit.get(el));
  unlit.set(el, setTimeout(() => {
    el.classList.remove('s-lit');
    unlit.delete(el);
  }, 2000));
}

watch(() => [state.section, state.lit, state.notes, state.overview, state.voice], ([section], [was]) => {
  if (section !== was) {
    main.value.scrollTop = 0;
    part.value = '';
    collect();
  }
  light();
}, {flush: 'post'});

const observer = new MutationObserver(collect);
onMounted(() => observer.observe(main.value, {childList: true}));
onBeforeUnmount(() => {
  observer.disconnect();
  unlit.forEach(clearTimeout);
});

window.addEventListener('focus', cabinet.focused);
onBeforeUnmount(() => window.removeEventListener('focus', cabinet.focused));
</script>

<template>
  <div class="s-window">
    <SNav
      v-model="state.section" v-model:query="state.find" :groups="GROUPS" :parts="parts" :part="part"
      :expanded="searching && !!state.overview" controls="s-found" :active="found ? found.active : ''"
      @jump="jump" @move="d => found && found.move(d)" @enter="found && found.open()"
    >
      <template #found><Found v-if="searching && state.overview" id="s-found" ref="found" /></template>
    </SNav>
    <main ref="main" class="s-main" @scroll="spy">
      <div class="drag" data-tauri-drag-region />
      <h2>{{ title }}</h2>
      <SNotice v-if="state.down" bad data-down>{{ state.down }}</SNotice>
      <SNotice v-if="state.note" :bad="state.note.bad" data-note>{{ state.note.text }}</SNotice>
      <template v-if="state.overview">
        <SNotice v-for="(text, i) in state.overview.problems || []" :key="i" bad>{{ text }}</SNotice>
        <component :is="VIEWS[state.section]" :key="`${state.section}-${state.epoch}`" />
      </template>
      <SEmpty v-else>Загружаю…</SEmpty>
    </main>
  </div>
</template>

<style scoped>
.drag{flex:none;height:var(--titlebar);margin:0 calc(-1 * var(--space-24)) calc(-1 * var(--titlebar))}
</style>

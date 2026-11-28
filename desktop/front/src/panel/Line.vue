<script setup>
import {computed, onBeforeUnmount, ref} from 'vue';
import SButton from '../components/SButton.vue';
import Markdown from './Markdown.js';
import {BROKEN, HEARD, time, usePanel} from './store.js';
import WORDS from '../words.json';

const props = defineProps({item: Object});
const {state, secretMenu, replyMenu, forgetSecret, retry, clip, markdown} = usePanel();

const line = computed(() => props.item.line);
const who = computed(() => (line.value.from === 'owner' ? 'owner' : 'sima'));
const src = computed(() => state.srcs[line.value.image]);
const stamp = computed(() => (line.value.heard ? `${HEARD[line.value.heard] ?? HEARD.app} · ${time(line.value.at)}` : time(line.value.at)));
const mine = computed(() => who.value === 'owner' && !line.value.hidden);

const retrying = ref(false);
function again() {
  retrying.value = true;
  retry(line.value.at).finally(() => { retrying.value = false; });
}


const asking = computed(() => who.value === 'sima' && line.value.ask != null && state.asks.some(a => a.id === line.value.ask));

function menu(e) {
  if (mine.value) {
    e.preventDefault();
    secretMenu(e.clientX, e.clientY, line.value.at);
  } else if (asking.value) {
    e.preventDefault();
    replyMenu(e.clientX, e.clientY, line.value.ask);
  }
}

const FORGET = 'похоже на секрет? убрать';
const armed = ref(false);
let timer;
function forget() {
  clearTimeout(timer);
  if (!armed.value) {
    armed.value = true;
    timer = setTimeout(() => { armed.value = false; }, 4000);
    return;
  }
  armed.value = false;
  forgetSecret(line.value.at);
}
onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <div v-if="BROKEN.has(line.kind)" class="s-line broken" :data-line="line.at">
    <span>{{ line.text }}</span>
    <time>{{ time(line.at) }}</time>
    <SButton v-if="line.retry && !state.retried.has(line.at)" :disabled="retrying" @click="again">{{ WORDS.button.retry }}</SButton>
  </div>
  <div v-else class="s-line" :class="[who, {draft: item.draft, recheck: item.recheck}]" :data-line="item.draft ? undefined : line.at" @contextmenu="menu">
    <div class="body">
      <small v-if="line.image && src === ''" class="gone" :data-picture="line.image">картинка уже удалена с сервера</small>
      <img v-else-if="line.image" class="picture" alt="картинка" :data-picture="line.image" :src="src || undefined">
      <Markdown v-if="who === 'sima'" :text="line.text" :caret="item.draft && !item.recheck" :render="markdown" />
      <template v-else><span v-if="line.quote" class="s-quote"><b>{{ state.name }}</b><span>{{ line.quote }}</span></span>{{ line.text }}</template>
      <small v-if="item.recheck" class="rechecking">перепроверяю…</small>
      <div v-if="line.clips?.length" class="clips">
        <SButton v-for="c in line.clips" :key="c.n" :title="`Послушать ${c.n}`" @click="clip(c.sound)">▶ {{ c.n }}</SButton>
      </div>
    </div>
    <div v-if="!item.draft" class="meta">
      <button v-if="mine && line.suspect" type="button" class="s-forget" :class="{confirm: armed}" title="Убрать реплику из истории и памяти" @click="forget">
        <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2.5" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>
        <span>{{ armed ? 'точно убрать?' : FORGET }}</span>
      </button>
      <time>{{ stamp }}</time>
    </div>
  </div>
</template>

<style scoped>
.picture{display:block;max-width:100%;max-height:260px;border-radius:var(--radius-12);margin:0 0 var(--space-4)}
.gone,.rechecking{display:block;font-size:12px;color:var(--muted);font-style:italic}
.rechecking{margin-top:var(--space-4)}
.recheck .body{opacity:.45}
.clips{display:flex;flex-wrap:wrap;gap:var(--space-8);margin-top:var(--space-8)}
.s-forget{gap:var(--space-4)}
.s-forget.confirm{color:var(--accent-ink);background:var(--vault)}
</style>

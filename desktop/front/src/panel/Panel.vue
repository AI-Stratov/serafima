<script setup>
import {computed, onBeforeUnmount, onMounted, provide} from 'vue';
import SButton from '../components/SButton.vue';
import SNotice from '../components/SNotice.vue';
import SGoal from '../components/SGoal.vue';
import SMenu from '../components/SMenu.vue';
import {createPanel} from './store.js';
import WORDS from '../words.json';
import Feed from './Feed.vue';
import Ask from './Ask.vue';
import Composer from './Composer.vue';
import Keys from './Keys.vue';
import Queue from './Queue.vue';
import Secret from './Secret.vue';
import Setup from './Setup.vue';

const props = defineProps({connect: Function, tauri: Object, markdown: Function, pictureStore: Function});
const panel = createPanel(props);
provide(panel.key, {...panel, markdown: props.markdown});
defineExpose({handle: panel.handle, state: panel.state});
const {state, goal} = panel;


const placeholder = computed(() => {
  if (state.goalMode) return WORDS.goal.prompt;
  const ask = state.asks[state.askAt];
  if (ask && state.tuning === ask.id) return 'Что поправить, например: да, но предел 2 часа';
  if (ask) return ask.options?.length ? 'Вариант кнопкой или словами' : 'Да, нет или словами';
  if (goal.value?.state === 'limit') return 'Да, нет или словами';
  return undefined;
});
const goalIndex = computed(() => state.goals.indexOf(goal.value));

const quiet = computed(() => !state.text.trim() && !state.image && !state.secret && !state.keys);

let unlisten;
onMounted(() => { unlisten = panel.listen(); });
onBeforeUnmount(() => unlisten());
</script>

<template>
  <div class="s-panel">
    <header class="s-titlebar" data-tauri-drag-region>
      <button type="button" class="name" title="Характеры: показать и сменить" @click="panel.persona">{{ state.name }}</button>
      <span v-if="state.down" class="status" role="status" :title="state.down">нет связи</span>
      <button type="button" class="to" title="Память, дела, правила, подключения" @click="panel.toCabinet">Кабинет</button>
    </header>
    <Setup v-if="state.setup.open" />
    <Feed />
    <SNotice v-if="state.down" bad data-down>{{ state.down }}</SNotice>
    <SNotice v-if="state.note" :bad="state.note.bad" data-note>{{ state.note.text }}</SNotice>
    <Keys v-if="state.keys" />
    <p v-if="state.status" class="mood" role="status">{{ state.status }}</p>
    <div v-if="state.quick.length && quiet" class="s-quick">
      <SButton v-for="text in state.quick" :key="text" :title="text" @click="panel.say(text)"><span>{{ text }}</span></SButton>
    </div>
    <div v-if="state.image" class="s-attached">
      <img class="thumb" :src="state.image.url" alt="картинка к сообщению">
      <SButton icon aria-label="Убрать картинку" title="Убрать картинку" @click="panel.detach">
        <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" /></svg>
      </SButton>
    </div>
    <template v-if="state.secret">
      <section v-if="state.asks.length" class="s-composer s-glass alone"><Ask /></section>
      <Secret :key="state.secret" />
    </template>
    <Composer v-else :placeholder="placeholder">
      <Ask v-if="state.asks.length" />
      <SGoal
        v-else-if="goal" :key="goal.id" :text="goal.text" :state="goal.state" :why="goal.why" :count="state.goals.length" :at="goalIndex"
        @pause="panel.pauseGoal(true)" @resume="panel.pauseGoal(false)" @next="panel.nextGoal"
      />
      <Queue v-if="state.queued.length" />
    </Composer>
    <SMenu v-if="state.menu" :key="state.menu.id" v-model:where="state.menu" :items="state.menu.items" />
  </div>
</template>

<style scoped>
.s-titlebar .name{min-width:0;overflow:hidden;text-overflow:ellipsis}
.s-titlebar .status{flex:none}
.mood{margin:0 var(--space-16) var(--space-4);font-size:12px;color:var(--muted)}
.s-quick .s-btn{max-width:100%}
.s-quick .s-btn span{overflow:hidden;text-overflow:ellipsis}
.alone :deep(.s-ask){border-bottom:none;border-radius:var(--radius-18)}
.thumb{width:auto;max-width:120px;height:64px;object-fit:cover}
</style>

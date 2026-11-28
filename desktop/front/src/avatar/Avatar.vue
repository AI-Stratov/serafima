<script setup>
import {computed, onBeforeUnmount, onMounted, ref} from 'vue';
import {createAvatar, unreadWord} from './store.js';
import {createPointer} from './touch.js';

const props = defineProps({connect: Function, tauri: Object, draw: Function});
const avatar = createAvatar(props);
const {state} = avatar;
defineExpose({handle: avatar.handle, state});

const pose = computed(() => props.draw(avatar.drawing.value));

const badge = computed(() => (state.say ? 0 : state.badge));
const told = computed(() => `${badge.value} ${unreadWord(badge.value)}`);
const pointer = createPointer({open: avatar.open, touch: avatar.touch, drag: () => props.tauri.window.getCurrentWindow().startDragging()});

const root = ref(null);
const HIT_PAD = 6;
let hitsSent = '';
function reportHits() {
  const parts = ['.fig', '.s-say', '.s-badge'].map(s => root.value?.querySelector(s)).filter(Boolean).map(el => {
    const r = el.getBoundingClientRect();
    return [r.left - HIT_PAD, r.top - HIT_PAD, r.width + HIT_PAD * 2, r.height + HIT_PAD * 2].map(Math.round);
  });
  const key = JSON.stringify(parts);
  if (key === hitsSent) return;
  hitsSent = key;
  props.tauri.core.invoke('hit_areas', {rects: parts}).catch(console.error);
}

let stop = [];
onMounted(() => {
  const unlisten = avatar.listen();
  const watcher = new MutationObserver(() => requestAnimationFrame(reportHits));
  watcher.observe(root.value, {subtree: true, childList: true, attributes: true, attributeFilter: ['class']});
  const every = setInterval(reportHits, 1000);
  requestAnimationFrame(reportHits);
  window.addEventListener('mousemove', pointer.move);
  window.addEventListener('mouseup', pointer.up);
  stop = [unlisten, () => watcher.disconnect(), () => clearInterval(every), pointer.stop,
    () => window.removeEventListener('mousemove', pointer.move), () => window.removeEventListener('mouseup', pointer.up)];
});
onBeforeUnmount(() => stop.forEach(f => f()));
</script>

<template>
  <div ref="root" class="s-avatar">
    <p v-if="state.say" class="s-say" :class="{trouble: state.say.trouble}" title="Открыть разговор" @click="avatar.open"><span class="text">{{ state.say.text }}</span></p>
    <div class="s-stage">
      <div class="pose" title="Серафима" @mousedown="pointer.down" @mousemove="pointer.hover" @mouseleave="pointer.leave" v-html="pose"></div>
      <button v-if="badge" type="button" class="s-badge" :aria-label="told" :title="told" @click="avatar.open">{{ badge > 99 ? '99+' : badge }}</button>
    </div>
  </div>
</template>

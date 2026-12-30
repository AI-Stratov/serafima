<script setup lang="ts">
import {computed, ref, watch} from 'vue';

const props = withDefaults(defineProps<{start: number; visible: boolean; showClock?: boolean}>(), {showClock: true});
const minute = 60_000;
const now = ref(Date.now());
const clock = new Intl.DateTimeFormat('ru-RU', {hour: '2-digit', minute: '2-digit'});
const remaining = computed(() => Math.ceil((props.start - now.value) / minute));
watch([() => props.start, () => props.visible], ([start, visible], _, onCleanup) => {
  if (!visible || typeof window === 'undefined') return;
  let timer: ReturnType<typeof setTimeout>;
  function update() {
    now.value = Date.now();
    const until = start - now.value;
    if (until > 0) timer = setTimeout(update, until % minute || minute);
  }
  update();
  onCleanup(() => clearTimeout(timer));
}, {immediate: true});
</script>

<template>
  <time :datetime="new Date(start).toISOString()">{{ remaining > 0 ? `Через ${remaining} мин` : 'Началась' }}<template v-if="showClock"> · {{ clock.format(start) }}</template></time>
</template>

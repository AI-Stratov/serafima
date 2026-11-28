<script setup>
import {onMounted, ref} from 'vue';

defineProps({

  items: Array,
});

const where = defineModel('where', {type: Object, required: true});
const menu = ref(null);

onMounted(() => {
  const m = menu.value;
  where.value = {
    ...where.value,
    x: Math.max(8, Math.min(where.value.x, innerWidth - m.offsetWidth - 8)),
    y: Math.max(8, Math.min(where.value.bottom == null ? where.value.y : where.value.bottom - m.offsetHeight, innerHeight - m.offsetHeight - 8)),
  };
});
</script>

<template>
  <div ref="menu" class="s-menu s-glass" role="menu" :style="{left: `${where.x}px`, top: `${where.y}px`}" @click.stop>
    <template v-for="(item, i) in items" :key="i">
      <div v-if="item.label" class="label">{{ item.label }}</div>
      <button v-else type="button" role="menuitem" @click="item.run">
        <span v-if="'tick' in item" class="tick">{{ item.tick ? '✓' : '' }}</span>
        <svg v-if="item.lock" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2.5" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>
        <span>{{ item.text }}</span>
      </button>
    </template>
  </div>
</template>

<style scoped>
.s-menu{position:fixed;z-index:20;width:max-content;max-width:calc(100vw - 16px)}
button{height:auto;min-height:var(--control-icon);padding-block:var(--space-4);white-space:normal}
</style>

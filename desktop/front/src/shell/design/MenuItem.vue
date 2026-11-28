<script setup lang="ts">

import {computed, ref} from 'vue';
import SMenu from '../../components/SMenu.vue';

export interface PublicMenuItem {
  readonly text: string;
  readonly tick?: boolean;
  readonly lock?: boolean;
}

const props = defineProps<{items: readonly PublicMenuItem[]}>();
const emit = defineEmits<{item: [index: number]}>();
const where = ref<{x: number; y: number}>({x: 0, y: 0});
const open = ref(false);
const anchor = ref<HTMLElement | null>(null);

const shown = computed(() => props.items.map((item, index) => ({text: item.text, tick: item.tick ?? false, lock: item.lock ?? false, run: () => {
  open.value = false;
  emit('item', index);
}})));

function toggle() {
  const host = anchor.value?.getBoundingClientRect();
  where.value = {x: host ? host.left : 8, y: host ? host.bottom + 4 : 8};
  open.value = !open.value;
}
</script>

<template>
  <span ref="anchor">
    <button type="button" class="s-btn" @click="toggle"><slot /></button>
    <SMenu v-if="open" v-model:where="where" :items="shown" />
  </span>
</template>

<template>
  <component :is="node" />
</template>

<script setup lang="ts">
import {h, type VNode} from 'vue';
import type {JsonObject} from '@serafima/ui-sdk';
import {UiSlot} from '@serafima/ui-sdk';

const props = defineProps<{slotId: string; context?: JsonObject}>();
const node: VNode = h(UiSlot as never, {slot_id: props.slotId, context: props.context ?? {}});
</script>

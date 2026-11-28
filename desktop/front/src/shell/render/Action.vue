<script setup lang="ts">

import {ref} from 'vue';
import type {UiActivate, UiBridgeContext} from '@serafima/ui-sdk';
import {executeActivate, type BindingSources, type ShellMountEnv} from '../render';
import Button from '../design/Button.vue';
import Status from '../design/Status.vue';

const props = defineProps<{title: string; activate: UiActivate; env: ShellMountEnv; ctx: UiBridgeContext; sources: BindingSources}>();
const bad = ref('');

async function run() {
  bad.value = '';
  try {
    await executeActivate(props.env, props.ctx, props.activate, props.sources);
  } catch (error) {
    bad.value = (error as {message?: string}).message ?? 'action failed';
  }
}
</script>

<template>
  <span>
    <Button :disabled="bad !== ''" @activate="run">{{ title }}</Button>
    <Status v-if="bad" bad>{{ bad }}</Status>
  </span>
</template>

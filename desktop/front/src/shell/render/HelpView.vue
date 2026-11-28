<script setup lang="ts">

import {onMounted, ref} from 'vue';
import type {UiBridgeContext, UiHelpRef} from '@serafima/ui-sdk';
import type {ShellMountEnv} from '../render';
import Status from '../design/Status.vue';

const props = defineProps<{docId?: string; helpRef: UiHelpRef; env: ShellMountEnv; ctx: UiBridgeContext}>();
const text = ref('');
const bad = ref('');

onMounted(async () => {
  try {
    const doc = await props.env.bridge.docsRead(props.ctx, {
      doc_id: props.docId ?? props.helpRef.local_id,
      section_id: props.helpRef.section_id,
      host_epoch: props.env.runtime.snapshot?.hostEpoch ?? '',
      catalog_revision: props.env.runtime.snapshot?.catalogRevision ?? '',
    });
    const summary = typeof doc === 'object' && doc !== null && !Array.isArray(doc)
      ? (doc as Record<string, unknown>)['text'] ?? (doc as Record<string, unknown>)['summary'] ?? (doc as Record<string, unknown>)['title']
      : null;
    text.value = typeof summary === 'string' ? summary : JSON.stringify(doc);
  } catch (error) {
    bad.value = (error as {message?: string}).message ?? 'docs unavailable';
  }
});
</script>

<template>
  <Status :bad="bad !== ''">{{ bad !== '' ? bad : text }}</Status>
</template>

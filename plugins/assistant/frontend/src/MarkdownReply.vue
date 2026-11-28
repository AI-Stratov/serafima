<script setup lang="ts">
import {computed} from 'vue';
import {renderReply} from './markdown';

const props = defineProps<{text: string}>();
const html = computed(() => renderReply(props.text));

</script>

<template>
  <div class="assistant-reply" data-testid="assistant-reply" aria-label="Ответ Симы" v-html="html" />
</template>

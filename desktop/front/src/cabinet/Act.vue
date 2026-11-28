<script setup>
import {ref} from 'vue';
import SButton from '../components/SButton.vue';
import {useCabinet} from './store.js';

const props = defineProps({act: Object, confirm: Boolean, link: Boolean});
const {act} = useCabinet();
const sent = ref(false);

function go() {
  sent.value = true;
  act(props.act).then(ok => { if (!ok) sent.value = false; });
}
</script>

<template>
  <SButton :confirm="confirm" :link="link" :disabled="sent" @click="go"><slot /></SButton>
</template>

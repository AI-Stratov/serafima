<script setup>
import {ref, watch} from 'vue';
import SIcon from './SIcon.vue';
import SFind from './SFind.vue';

const props = defineProps({groups: Array, parts: Array, part: String, controls: String, expanded: Boolean, active: String});
const emit = defineEmits(['jump', 'enter', 'move']);
const current = defineModel({type: String});
const query = defineModel('query', {type: String, default: ''});

const nav = ref(null);
watch(query, (now, was) => {
  if (now && !was) nav.value.scrollTop = 0;
});

function pick(id) {
  if (id === current.value) emit('jump', props.parts[0]);
  query.value = '';
  current.value = id;
}
</script>

<template>
  <nav ref="nav" class="s-nav" aria-label="Разделы" data-tauri-drag-region>
    <SFind
      v-model="query" placeholder="Поиск" label="Поиск по кабинету" :controls="controls" :expanded="expanded" :active="active"
      @enter="emit('enter')" @move="d => emit('move', d)"
    />
    <slot name="found" />
    <template v-for="[label, items] in groups" :key="label">
      <div class="label">{{ label }}</div>
      <template v-for="[id, title, icon] in items" :key="id">
        <button
          type="button" :data-section="id" :class="{on: id === current}" :aria-current="id === current ? 'page' : undefined"
          :aria-expanded="String(id === current)" @click="pick(id)"
        ><SIcon :name="icon" /><span>{{ title }}</span></button>
        <div v-if="id === current && parts.length" class="sub" role="group" :aria-label="`Части раздела «${title}»`">
          <button
            v-for="p in parts" :key="p" type="button" :class="{here: p === part}" :aria-current="p === part ? 'location' : undefined"
            @click="emit('jump', p)"
          >{{ p }}</button>
        </div>
      </template>
    </template>
  </nav>
</template>

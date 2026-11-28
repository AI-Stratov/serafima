<script setup>
import SButton from './SButton.vue';
import SButtons from './SButtons.vue';
import SChoices from './SChoices.vue';

defineProps({

  title: String,

  why: String,
  options: {type: Array, default: () => []},
  texts: {type: Array, default: () => []},
  more: Number,
  foreign: String,
  answered: Boolean,
});
defineEmits(['start', 'later', 'tune', 'pick', 'next']);
</script>

<template>
  <section class="s-ask s-offer" aria-label="Предложение">
    <div class="head">
      <div class="main">
        <p class="title">{{ title }}</p>
        <p v-if="foreign" class="foreign">
          <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 1.8h5l3 3v9.4H4z" /><path d="M9 1.8v3h3M6.2 8.5h3.6M6.2 11h3.6" /></svg>
          <span>{{ foreign }}</span>
        </p>
        <p v-if="why" class="why">{{ why }}</p>
      </div>
      <SButton v-if="more" link @click="$emit('next')">ещё {{ more }}</SButton>
      <SButton icon class="close" aria-label="Не сейчас" title="Не сейчас" :disabled="answered" @click="$emit('later')">
        <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" /></svg>
      </SButton>
    </div>
    <slot />
    <SChoices v-if="options.length" :options="options" :texts="texts" :answered="answered" @pick="i => $emit('pick', i)" />
    <SButtons>
      <SButton class="tune" title="Ответить словами, чтобы поправить перед стартом" @click="$emit('tune')">Настроить</SButton>
      <SButton :disabled="answered" @click="$emit('later')">Не сейчас</SButton>
      <SButton primary :disabled="answered" @click="$emit('start')">Начать</SButton>
    </SButtons>
  </section>
</template>

<script setup>
defineProps({name: String});
const PATHS = {
  cases: ['M5.3 8.2l1.8 1.8 3.6-3.9'],
  journal: ['M2.9 8a5.1 5.1 0 1 0 1.5-3.6', 'M2.6 2.6v2.3h2.3', 'M8 5.3V8l1.9 1.2'],
  attention: ['M4 11.3V7.2a4 4 0 0 1 8 0v4.1l1.1 1.2H2.9z', 'M6.6 14a1.5 1.5 0 0 0 2.8 0'],
  trust: ['M8 1.8l5 2v4c0 3-2.1 5.1-5 6.4-2.9-1.3-5-3.4-5-6.4v-4z', 'M5.8 8l1.5 1.5 2.9-3'],
  skills: ['M9 1.8L3.8 9H8l-1 5.2L12.2 7H8z'],
  knowledge: ['M8 4.2C6.4 3 4.4 2.7 2.5 3.3v9.4c1.9-.6 3.9-.3 5.5.9 1.6-1.2 3.6-1.5 5.5-.9V3.3C11.6 2.7 9.6 3 8 4.2z', 'M8 4.2v9.4'],
  body: ['M8 5.2V3'],
  sima: ['M3.2 13.6c.8-2.2 2.6-3.4 4.8-3.4s4 1.2 4.8 3.4'],
  search: ['M10.2 10.2l3.3 3.3'],
  close: ['M5 5l6 6M11 5l-6 6'],
  chev: ['M6.2 4l4 4-4 4'],
};
</script>

<template>
  <svg class="s-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <rect v-if="name === 'cases'" x="2.5" y="2.5" width="11" height="11" rx="2.5" />
    <template v-if="name === 'body'">
      <rect x="2.8" y="5.2" width="10.4" height="7.8" rx="2.4" />
      <circle cx="8" cy="2.4" r=".7" />
      <path d="M6 9.1h.01M10 9.1h.01" stroke-width="2" />
    </template>
    <circle v-if="name === 'sima'" cx="8" cy="5.9" r="2.6" />
    <circle v-if="name === 'search'" cx="7" cy="7" r="4.3" />
    <path v-for="d in PATHS[name]" :key="d" :d="d" />
  </svg>
</template>

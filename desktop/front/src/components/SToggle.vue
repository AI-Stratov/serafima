<script setup>
const on = defineModel({type: Boolean});
</script>

<template>
  <button type="button" role="switch" class="s-toggle" :class="{on}" :aria-checked="String(on)" @click="on = !on" />
</template>

<script setup lang="ts">
import type {ThemePreference} from '../types';

const model = defineModel<ThemePreference>({required: true});
const choices = [
  {value: 'auto', label: 'Как в системе'},
  {value: 'light', label: 'Светлый'},
  {value: 'dark', label: 'Тёмный'},
] as const;
</script>

<template>
  <fieldset class="appearance-picker">
    <legend>Режим</legend>
    <div class="appearance-options">
      <label v-for="choice in choices" :key="choice.value">
        <input type="radio" name="appearance" v-model="model" :value="choice.value">
        <span class="appearance-swatch" aria-hidden="true">
          <span v-if="choice.value !== 'dark'" class="scene"><i /></span>
          <span v-if="choice.value !== 'light'" class="scene dark" :class="{split: choice.value === 'auto'}"><i /></span>
        </span>
        {{ choice.label }}
      </label>
    </div>
  </fieldset>
</template>

<style scoped>
.appearance-picker { padding: 0; margin: 0; border: 0; min-width: 0; }
legend { font-size: 13px; font-weight: 500; padding: 0 0 7px; }
.appearance-options { display: grid; grid-template-columns: repeat(3, minmax(0,1fr)); gap: 6px; }
label { position: relative; display: grid; min-width: 0; text-align: center; padding: 5px 5px 6px; gap: 5px; border-radius: var(--r-card); background: var(--wash); box-shadow: inset 0 0 0 .5px var(--hair); color: var(--glass-text-sub, var(--sub)); font-size: 12px; line-height: 15px; font-weight: 490; }
input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; z-index: 1; cursor: pointer; }
label:has(:checked) { background: var(--selected); box-shadow: inset 0 0 0 1.5px var(--focus); font-weight: 620; }
label:has(:focus-visible) { outline: 2px solid var(--focus); outline-offset: 2px; }
.appearance-swatch { display: block; position: relative; height: 58px; overflow: hidden; border-radius: var(--r-button); }
.scene { position: absolute; inset: 0; background: center 65% / cover no-repeat url('./light.jpg'); }
.scene.dark { background-image: url('./dark.jpg'); }
.scene.split { clip-path: inset(0 0 0 50%); }
.scene i { position: absolute; left: 21%; top: 17%; width: 63%; height: 73%; overflow: hidden; border-radius: 5px; background: rgba(246,245,242,.9); color: #67645e; box-shadow: 0 1px 5px #201d2766, inset 0 0 0 .5px #fff9; }
.dark i { background: rgba(34,34,38,.94); color: #a8a7ae; box-shadow: 0 1px 5px #0008, inset 0 0 0 .5px #fff3; }
.scene i::before, .scene i::after { content: ''; position: absolute; left: 12%; height: 7%; background: currentColor; border-radius: 4px; }
.scene i::before { top: 23%; width: 40%; opacity: .81; }
.scene i::after { top: 47%; width: 72%; opacity: .38; box-shadow: 0 6px; }
</style>

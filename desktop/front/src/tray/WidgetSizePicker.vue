<script setup lang="ts">
import formats from './widgetFormats.json';
import type {WidgetSize} from './types';

const model = defineModel<WidgetSize>({required: true});
</script>

<template>
  <fieldset class="widget-formats">
    <legend>Размер виджета</legend>
    <div class="widget-format-options">
      <label v-for="(format, key) in formats" :key="key" class="widget-format">
        <input v-model="model" type="radio" name="widget-size" :value="key">
        <span class="widget-format-shape" aria-hidden="true" :style="{'--format-width': format.width + 'px', '--format-height': format.height + 'px'}" />
        <span class="widget-format-label">{{ format.label }}</span>
        <small>{{ format.width }}×{{ format.height }}</small>
      </label>
    </div>
  </fieldset>
</template>

<style scoped>
.widget-formats { margin: 0; min-width: 0; padding: 0; border: 0; }
.widget-formats legend { font-size: 13px; font-weight: 500; padding: 0 0 7px; }
.widget-format-options { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4px; }
.widget-format { position: relative; display: grid; align-content: end; justify-items: center; gap: 2px; min-width: 0; padding: 6px 2px; color: var(--glass-text-sub, var(--sub)); }
.widget-format input { appearance: none; position: absolute; inset: 0; margin: 0; width: 100%; height: 100%; cursor: pointer; border: 0; border-radius: var(--r-button); background: transparent; }
.widget-format input:hover { background: var(--hover); }
.widget-format input:checked { box-shadow: inset 0 0 0 1.5px var(--focus); background: var(--selected); }
.widget-format input:focus-visible { outline: 2px solid var(--focus); outline-offset: 1px; }
.widget-format-shape { display: grid; place-items: center; height: 32px; color: var(--glass-text-meta, var(--meta)); }
.widget-format-shape::before { content: ''; width: calc(var(--format-width) * .155); height: calc(var(--format-height) * .155); border-radius: 3px; background: var(--wash); box-shadow: inset 0 0 0 1px currentColor; }
.widget-format-label, .widget-format small, .widget-format-shape { position: relative; pointer-events: none; }
.widget-format-label { font-size: 12px; line-height: 15px; font-weight: 490; }
.widget-format:has(:checked) .widget-format-label { font-weight: 620; }
.widget-format small { color: var(--glass-text-meta, var(--meta)); font-size: 10px; line-height: 13px; font-variant-numeric: tabular-nums; }
</style>

<script setup lang="ts">
import {onMounted, onUnmounted, ref, useId, watch} from 'vue';
import type {OrbState} from './presence';

const props = defineProps<{state: OrbState; level: number; visible: boolean; reducedMotion: boolean; size: number}>();
const fillId = useId();
const coreRadius = ref(9);
const haloRadius = ref(12);
const ringRadius = ref(10);
const angle = ref(0);
const FRAME_MS = 1000 / 30;
const BREATH_MS = 4800;
const ORBIT_MS = 3200;
const ATTACK_MS = 60;
const RELEASE_MS = 180;
let frame: number | null = null;
let previous = 0;
let elapsed = 0;
let amplitude = 0;
let mounted = false;

function active(): boolean {
  if (!mounted || !props.visible || props.reducedMotion) return false;
  return props.state === 'idle' || props.state === 'working' ||
    (props.state === 'listening' && props.level !== amplitude);
}

function tick(now: number): void {
  frame = null;
  if (!active()) return;
  const delta = now - previous;
  if (delta + 0.000001 >= FRAME_MS) {
    elapsed += delta;
    previous = now;
    if (props.state === 'idle') {
      const breath = .6 * Math.sin(2 * Math.PI * elapsed / BREATH_MS);
      coreRadius.value = 9 + breath;
      haloRadius.value = 12 + breath;
    } else if (props.state === 'working') {
      angle.value = (elapsed % ORBIT_MS) * 360 / ORBIT_MS;
    } else {
      const tau = props.level > amplitude ? ATTACK_MS : RELEASE_MS;
      amplitude += (props.level - amplitude) * -Math.expm1(-delta / tau);
      if (Math.abs(props.level - amplitude) < .001) amplitude = props.level;
      ringRadius.value = haloRadius.value = 10 + 4 * amplitude;
    }
  }
  if (active()) frame = requestAnimationFrame(tick);
}

function start(): void {
  if (frame !== null || !active()) return;
  previous = performance.now();
  frame = requestAnimationFrame(tick);
}

function stop(): void {
  if (frame !== null) cancelAnimationFrame(frame);
  frame = null;
}

function reset(restoreLevel: boolean): void {
  stop();
  if (!props.visible) return;
  elapsed = 0;
  amplitude = restoreLevel && props.state === 'listening' ? props.level : 0;
  coreRadius.value = 9;
  ringRadius.value = props.reducedMotion ? 12 : 10 + 4 * amplitude;
  haloRadius.value = props.state === 'listening' ? ringRadius.value : 12;
  angle.value = 0;
  start();
}

watch(
  [() => props.visible, () => props.reducedMotion, () => props.state],
  ([visible], [wasVisible, wasReduced]) => reset(visible && (!wasVisible || wasReduced)),
);
watch(() => props.level, start);
onMounted(() => { mounted = true; reset(true); });
onUnmounted(() => { mounted = false; stop(); });
</script>

<template>
  <svg
    class="presence-orb" :class="'presence-orb--' + state" viewBox="0 0 32 32"
    :width="size" :height="size" aria-hidden="true" focusable="false"
  >
    <template v-if="state === 'degraded' || state === 'offline'">
      <circle cx="16" cy="16" r="6" :fill="state === 'offline' ? 'none' : 'currentColor'" stroke="currentColor"/>
    </template>
    <template v-else>
      <defs>
        <radialGradient :id="fillId" cx=".32" cy=".28" r=".78">
          <stop offset="0" style="stop-color: var(--shine)"/>
          <stop offset=".48" stop-color="currentColor" stop-opacity=".78"/>
          <stop offset="1" stop-color="currentColor"/>
        </radialGradient>
      </defs>
      <circle cx="16" cy="16" :r="haloRadius" fill="currentColor" opacity=".12"/>
      <circle cx="16" cy="16" :r="coreRadius" :fill="'url(#' + fillId + ')'"/>
      <circle
        v-if="state === 'listening'" cx="16" cy="16" :r="ringRadius" fill="none" stroke="currentColor"
        stroke-width="1.25" stroke-linecap="round" pathLength="100"
        stroke-dasharray="82 18" transform="rotate(-57.6 16 16)"
      />
      <g v-if="state === 'working'" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round">
        <ellipse cx="15" cy="16" rx="11.5" ry="7" pathLength="100" stroke-dasharray="68 32" :transform="'rotate(' + angle + ' 16 16)'"/>
        <ellipse cx="17" cy="16" rx="7" ry="11.5" pathLength="100" stroke-dasharray="50 50" :transform="'rotate(' + -angle + ' 16 16)'"/>
      </g>
      <g v-if="state === 'attention'">
        <circle cx="16" cy="16" r="11" fill="none" stroke="currentColor"/>
        <circle cx="27" cy="9.65" r="2" fill="currentColor" stroke="var(--glass-solid)"/>
      </g>
    </template>
  </svg>
</template>

<style scoped>
.presence-orb { display: block; flex: none; pointer-events: none; color: var(--accent) }
.presence-orb--attention { color: var(--foreign) }
.presence-orb--degraded { color: var(--warn) }
.presence-orb--offline { color: var(--muted) }
</style>

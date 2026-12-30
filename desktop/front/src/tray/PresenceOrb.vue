<script setup lang="ts">
import {computed, onUnmounted, ref, useId, watch} from 'vue';
import type {OrbState} from './presence';

const props = withDefaults(defineProps<{
  state: OrbState;
  level?: number;
  visible?: boolean;
  reducedMotion?: boolean;
  size?: number;
}>(), {
  level: 0,
  visible: true,
  reducedMotion: false,
  size: 20,
});

const gradientId = useId();
const coreRef = ref<SVGCircleElement | null>(null);
const ringRef = ref<SVGCircleElement | null>(null);

const FRAME_MS = 1000 / 30;
const ATTACK_TAU = 60;
const RELEASE_TAU = 180;
const PERIOD: Record<OrbState, number> = {
  idle: 4200,
  attention: 2400,
  working: 1400,
  listening: 0,
  degraded: 0,
  offline: 0,
};

let rafId: number | null = null;
let lastFrame = 0;
let lastTickNow = 0;
let amp = 0;
let wasListening = false;

function stop(): void {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
}

function clampLevel(val: number): number {
  return Math.max(0, Math.min(1, val));
}

function staticCore(): string {
  if (props.state === 'listening') return '7.2';
  if (props.state === 'working') return '7.0';
  return '6.8';
}

function tick(now: number): void {
  rafId = null;
  if (!props.visible || props.reducedMotion) return;
  if (now - lastFrame < FRAME_MS - 1) {
    rafId = requestAnimationFrame(tick);
    return;
  }
  const dt = Math.max(0, now - lastTickNow);
  lastFrame = now;
  lastTickNow = now;

  const phase = (now * 2 * Math.PI) / (PERIOD[props.state] || 2400);
  if (props.state === 'listening') {
    const target = clampLevel(props.level);
    const tau = target > amp ? ATTACK_TAU : RELEASE_TAU;
    amp += (target - amp) * (1 - Math.exp(-dt / tau));
    coreRef.value?.setAttribute('r', (6.8 + 0.8 * amp).toFixed(2));
    ringRef.value?.setAttribute('r', (10 + 4 * amp).toFixed(2));
  } else {
    amp = 0;
    const delta = props.state === 'working' ? 0.55 : props.state === 'attention' ? 0.45 : 0.35;
    coreRef.value?.setAttribute('r', (6.8 + delta * (0.5 + 0.5 * Math.sin(phase))).toFixed(2));
  }
  rafId = requestAnimationFrame(tick);
}

function syncLoop(): void {
  stop();
  lastFrame = 0;
  const listening = props.state === 'listening';
  if (listening && wasListening && props.visible && !props.reducedMotion) {
    amp = clampLevel(props.level);
  } else {
    amp = 0;
  }
  wasListening = listening;
  coreRef.value?.setAttribute('r', staticCore());
  const ringR = listening && !props.reducedMotion ? String(10 + 4 * amp) : listening ? '12' : '11.2';
  ringRef.value?.setAttribute('r', ringR);
  const animated = listening || props.state === 'idle' || props.state === 'attention' || props.state === 'working';
  if (props.visible && !props.reducedMotion && animated) {
    rafId = requestAnimationFrame(tick);
  }
}

watch(() => [props.state, props.visible, props.reducedMotion] as const, syncLoop, {
  immediate: true,
  flush: 'post',
});
onUnmounted(stop);

const strokeWidth = computed(() => (props.size <= 22 ? 1.8 : 1.7));
const fillId = computed(() => `url(#${gradientId})`);
</script>

<template>
  <svg
    :class="['tray-orb', `tray-orb--${state}`]"
    :width="size"
    :height="size"
    viewBox="0 0 32 32"
    aria-hidden="true"
  >
    <defs>
      <radialGradient :id="gradientId" cx="35%" cy="30%" r="72%">
        <stop offset="0%" style="stop-color: var(--orb-light)" />
        <stop offset="56%" style="stop-color: var(--orb-mid)" />
        <stop offset="100%" style="stop-color: var(--orb-deep)" />
      </radialGradient>
    </defs>
    <circle cx="16" cy="16" r="14" class="tray-orb-rim" fill="none" stroke="var(--orb-line)" :stroke-width="strokeWidth" />
    <circle ref="coreRef" cx="16" cy="16" :r="staticCore()" class="tray-orb-core" :fill="fillId" />
    <circle cx="13.8" cy="13.5" r="1.4" class="tray-orb-glint" fill="var(--orb-line)" opacity="0.72" />
    <circle
      v-if="state === 'listening'"
      ref="ringRef"
      cx="16"
      cy="16"
      r="12"
      class="tray-orb-ring"
      fill="none"
      stroke="var(--orb-line)"
      stroke-width="1.6"
      stroke-dasharray="82 18"
      pathLength="100"
    />
  </svg>
</template>

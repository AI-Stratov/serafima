import {computed, onMounted, onUnmounted, ref} from 'vue';
import {getTrayApi, releaseTrayListener} from './tauriTransport';
import type {VoicePhase} from './presence';

interface SurfaceSnapshot {
  readonly revision: number;
  readonly visible: boolean;
  readonly voice: VoicePhase;
  readonly level: number;
}

function isSnapshot(value: unknown): value is SurfaceSnapshot {
  if (!value || typeof value !== 'object') return false;
  const data = value as Partial<SurfaceSnapshot>;
  return typeof data.revision === 'number' && Number.isSafeInteger(data.revision) &&
    typeof data.visible === 'boolean' && typeof data.level === 'number' && Number.isFinite(data.level) &&
    (data.voice === 'idle' || data.voice === 'recording' || data.voice === 'transcribing');
}

export function useTraySurface() {
  const api = getTrayApi();
  const nativeVisible = ref(!api);
  const pageVisible = ref(typeof document !== 'undefined' && !document.hidden);
  const motion = typeof window === 'undefined' ? undefined : window.matchMedia?.('(prefers-reduced-motion: reduce)');
  const reducedMotion = ref(motion?.matches ?? false);
  const surfaceVisible = computed(() => nativeVisible.value && pageVisible.value);
  const voice = ref<VoicePhase>('idle');
  const sample = ref(0);
  const level = computed(() => surfaceVisible.value && !reducedMotion.value ? sample.value : 0);
  let lastRevision = -1;
  let disposed = false;
  let unlisten: (() => void) | undefined;
  function apply(value: unknown): void {
    if (disposed || !isSnapshot(value) || value.revision <= lastRevision) return;
    lastRevision = value.revision;
    nativeVisible.value = value.visible;
    voice.value = value.voice;
    sample.value = value.level;
  }
  const onVisibility = () => { pageVisible.value = !document.hidden; };
  const onMotion = () => { reducedMotion.value = motion?.matches ?? false; };
  onMounted(async () => {
    document.addEventListener('visibilitychange', onVisibility);
    motion?.addEventListener('change', onMotion);
    if (!api) return;
    try {
      const release = await api.event.listen('tray://surface', event => apply(event.payload));
      if (disposed) {
        await releaseTrayListener(release);
        return;
      }
      unlisten = release;
      apply(await api.core.invoke<SurfaceSnapshot>('ui_tray_surface'));
    } catch {
      if (!disposed && lastRevision < 0) nativeVisible.value = false;
    }
  });
  onUnmounted(() => {
    disposed = true;
    if (unlisten) void releaseTrayListener(unlisten);
    document.removeEventListener('visibilitychange', onVisibility);
    motion?.removeEventListener('change', onMotion);
  });
  return {surfaceVisible, reducedMotion, voice, level};
}

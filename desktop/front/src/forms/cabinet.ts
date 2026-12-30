import {onBeforeUnmount, onMounted, ref} from 'vue';

export interface CabinetFormPayload {
  readonly title?: string;
  readonly renderer: string;
  readonly query?: {readonly id?: string; readonly contract?: string};
  readonly fields: readonly {
    readonly id: string;
    readonly label: string;
    readonly type: string;
    readonly options?: readonly {readonly value: string; readonly label: string}[];
  }[];
  readonly actions: readonly {
    readonly id: string;
    readonly title: string;
    readonly command_ref: {readonly local_id: string};
    readonly input_fields: readonly string[];
  }[];
  readonly revision_field?: string;
}

export interface CabinetCommandResult {
  readonly status: 'known' | 'pending' | 'blocked' | 'unknown';
  readonly receipt: {readonly resource_revision: string | null; readonly result: Readonly<Record<string, unknown>>} | null;
  readonly error?: string | null;
}

interface CabinetFormBinding {
  read(): Promise<unknown>;
  apply(action: CabinetFormPayload['actions'][number], input: Record<string, string>, revision: string | null): Promise<CabinetCommandResult>;
  error(reason: unknown, fallback: string): string;
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function useCabinetForm(payload: CabinetFormPayload, binding: CabinetFormBinding) {
  const values = ref<Record<string, string>>({});
  const revision = ref<string | null>(null);
  const bad = ref('');
  const saved = ref(false);
  const phase = ref<'idle' | 'loading' | 'ready' | 'saving' | 'error'>('idle');
  let disposed = false;

  async function load() {
    if (disposed || phase.value === 'loading' || phase.value === 'saving') return;
    phase.value = 'loading';
    bad.value = '';
    saved.value = false;
    try {
      const row = await binding.read();
      if (disposed) return;
      const entries: [string, string][] = [];
      for (const field of payload.fields) {
        const value = record(row) ? row[field.id] : undefined;
        if (typeof value !== 'string') {
          bad.value = 'Не удалось прочитать настройку.';
          phase.value = 'error';
          return;
        }
        entries.push([field.id, value]);
      }
      const nextRevision = record(row) && payload.revision_field ? row[payload.revision_field] : null;
      if (!record(row) || (payload.revision_field && (typeof nextRevision !== 'string' || !nextRevision))) {
        bad.value = 'Не удалось прочитать версию настройки.';
        phase.value = 'error';
        return;
      }
      values.value = Object.fromEntries(entries);
      revision.value = typeof nextRevision === 'string' ? nextRevision : null;
      phase.value = 'ready';
    } catch (reason) {
      if (disposed) return;
      phase.value = 'error';
      bad.value = binding.error(reason, 'Не удалось загрузить настройку.');
    }
  }

  async function run(action: CabinetFormPayload['actions'][number]) {
    if (disposed || phase.value !== 'ready') return;
    const input: [string, string][] = [];
    for (const id of action.input_fields) {
      const value = values.value[id];
      if (typeof value !== 'string') {
        bad.value = 'Не задано значение для сохранения.';
        return;
      }
      input.push([id, value]);
    }
    phase.value = 'saving';
    bad.value = '';
    saved.value = false;
    try {
      const {status, receipt, error} = await binding.apply(action, Object.fromEntries(input), revision.value);
      if (disposed) return;
      if (status === 'blocked') {
        const code = error?.match(/^([a-z][a-z0-9_]*)(?::|$)/)?.[1];
        phase.value = 'error';
        bad.value = binding.error({code}, 'Не удалось сохранить настройку.');
        return;
      }
      if (status !== 'known' || !receipt || !record(receipt.result)
        || (payload.revision_field && (typeof receipt.resource_revision !== 'string' || !receipt.resource_revision))) {
        bad.value = 'Не удалось подтвердить сохранение. Обновите настройку.';
        phase.value = 'error';
        return;
      }
      for (const [id] of input) {
        const canonical = receipt.result[id];
        if (typeof canonical === 'string') values.value[id] = canonical;
      }
      revision.value = typeof receipt.resource_revision === 'string' ? receipt.resource_revision : null;
      phase.value = 'ready';
      saved.value = true;
    } catch (reason) {
      if (disposed) return;
      phase.value = 'error';
      bad.value = binding.error(reason, 'Не удалось сохранить настройку.');
    }
  }

  onMounted(load);
  onBeforeUnmount(() => { disposed = true; });
  return {values, phase, bad, saved, load, run};
}

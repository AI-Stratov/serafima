import {onUnmounted, reactive} from 'vue';
import {formatError} from './errors';

export const FEEDBACK_TTL_MS = 4_000;

export interface ActionFeedbackState {
  busy: boolean;
  message: string;
  isError: boolean;
}

export interface ActionFeedbackRunner {
  readonly state: ActionFeedbackState;
  setValidationError(message: string): void;
  run(action: () => Promise<string>): Promise<void>;
}

export function useActionFeedback(): ActionFeedbackRunner {
  const state = reactive<ActionFeedbackState>({
    busy: false,
    message: '',
    isError: false,
  });
  let clearTimer: ReturnType<typeof setTimeout> | null = null;

  function stopTimer(): void {
    if (clearTimer !== null) {
      clearTimeout(clearTimer);
      clearTimer = null;
    }
  }

  let disposed = false;
  onUnmounted(() => {
    disposed = true;
    stopTimer();
  });

  return {
    state,
    setValidationError(message: string): void {
      if (disposed) return;
      stopTimer();
      state.isError = true;
      state.message = message;
    },
    async run(action: () => Promise<string>): Promise<void> {
      if (disposed || state.busy) return;
      stopTimer();
      state.busy = true;
      state.message = '';
      state.isError = false;
      try {
        const notice = await action();
        if (disposed) return;
        state.message = notice;
        if (notice) {
          clearTimer = setTimeout(() => {
            clearTimer = null;
            if (!state.isError && state.message === notice) {
              state.message = '';
            }
          }, FEEDBACK_TTL_MS);
        }
      } catch (err) {
        if (disposed) return;
        state.isError = true;
        state.message = formatError(err);
      } finally {
        if (!disposed) state.busy = false;
      }
    },
  };
}

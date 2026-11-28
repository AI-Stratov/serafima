import {onUnmounted, reactive} from 'vue';
import {formatError} from './errors';

const FEEDBACK_TTL_MS = 4_000;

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

  onUnmounted(stopTimer);

  return {
    state,
    setValidationError(message: string): void {
      stopTimer();
      state.isError = true;
      state.message = message;
    },
    async run(action: () => Promise<string>): Promise<void> {
      stopTimer();
      state.busy = true;
      state.message = '';
      state.isError = false;
      try {
        const notice = await action();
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
        state.isError = true;
        state.message = formatError(err);
      } finally {
        state.busy = false;
      }
    },
  };
}

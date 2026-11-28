import type {Awaitable} from '@serafima/ui-sdk';

export interface Scheduler {
  schedule(fn: () => void, ms: number): unknown;
  cancel(handle: unknown): void;
  now(): number;
}

export const realScheduler: Scheduler = {
  schedule: (fn, ms) => setTimeout(fn, ms),
  cancel: handle => clearTimeout(handle as ReturnType<typeof setTimeout>),
  now: () => Date.now(),
};

export interface DisposalUnit {
  readonly key: string;
  readonly run: () => Awaitable<void>;
}

export interface DisposalOutcome {
  readonly timedOut: boolean;
  readonly failed: readonly string[];
  readonly settled: Promise<void>;
}

export const DISPOSE_TIMEOUT_MS = 2000;

export async function runDisposal(units: readonly DisposalUnit[], scheduler: Scheduler, timeoutMs: number = DISPOSE_TIMEOUT_MS): Promise<DisposalOutcome> {
  const finished = new Set<string>();
  let rejected: readonly string[] = [];
  const all = Promise.all(
    units.map(async unit => {
      try {
        await unit.run();
      } catch {
        rejected = [...rejected, unit.key];
      } finally {
        finished.add(unit.key);
      }
    }),
  ).then(() => undefined);
  let fireTimeout: () => void = () => {};
  const timeoutFired = new Promise<void>(resolve => {
    fireTimeout = () => resolve();
  });
  let timedOut = false;
  const handle = scheduler.schedule(() => {
    timedOut = true;
    fireTimeout();
  }, timeoutMs);
  const winner = await Promise.race([
    all.then(() => 'done' as const),
    timeoutFired.then(() => 'timeout' as const),
  ]);
  const timedOutFinal = winner === 'timeout' && timedOut;
  if (!timedOutFinal) {
    scheduler.cancel(handle);
  }
  return {
    timedOut: timedOutFinal,
    failed: timedOutFinal ? units.filter(unit => !finished.has(unit.key)).map(unit => unit.key) : rejected,
    settled: all,
  };
}

import {createMountScope, createUiPluginContext, scopeInternalsOf, testDesign} from '@serafima/ui-sdk';
import {createCompositionRuntime, registerMount, releaseMount, disposeComposition} from '../../front/src/shell/composition';
import {describe, expect, it} from 'vitest';
import {runDisposal, type Scheduler} from '../../front/src/shell/lifecycle';

function fakeClock(): {scheduler: Scheduler; advance: (ms: number) => void} {
  let time = 0;
  const timers = new Map<number, {at: number; fn: () => void}>();
  let nextId = 1;
  const scheduler: Scheduler = {
    now: () => time,
    schedule(fn, ms) {
      const id = nextId;
      nextId += 1;
      timers.set(id, {at: time + ms, fn});
      return id;
    },
    cancel(handle) {
      timers.delete(handle as number);
    },
  };
  return {
    scheduler,
    advance: ms => {
      time += ms;
      for (const [id, timer] of [...timers]) {
        if (timer.at <= time) {
          timers.delete(id);
          timer.fn();
        }
      }
    },
  };
}

describe('runDisposal', () => {
  it('runs every unit and reports no failures', async () => {
    const done: string[] = [];
    const {scheduler} = fakeClock();
    const outcome = await runDisposal(
      [
        {key: 'a', run: async () => {
          done.push('a');
        }},
        {key: 'b', run: () => {
          done.push('b');
        }},
      ],
      scheduler,
      2000,
    );
    await outcome.settled;
    expect(done).toEqual(['a', 'b']);
    expect(outcome.timedOut).toBe(false);
    expect(outcome.failed).toEqual([]);
  });

  it('marks only unfinished owners cleanup_failed at timeout', async () => {
    const {scheduler, advance} = fakeClock();
    let releaseFinished: (() => void) | undefined;
    const finished = new Promise<void>(resolve => {
      releaseFinished = resolve;
    });
    const pending = runDisposal(
      [
        {key: 'slow', run: () => new Promise<void>(() => {})},
        {key: 'finishing', run: async () => {
          await finished;
        }},
      ],
      scheduler,
      2000,
    );
    await Promise.resolve();
    advance(1000);
    releaseFinished?.();
    await new Promise(resolve => setTimeout(resolve, 0));
    advance(1100);
    const outcome = (await pending) as {timedOut: boolean; failed: readonly string[]};
    expect(outcome.timedOut).toBe(true);
    expect(outcome.failed).toEqual(['slow']);
  });

  it('reports rejected units as failed without timeout', async () => {
    const {scheduler} = fakeClock();
    const outcome = await runDisposal([{key: 'boom', run: () => Promise.reject(new Error('x'))}], scheduler, 2000);
    await outcome.settled;
    expect(outcome.timedOut).toBe(false);
    expect(outcome.failed).toEqual(['boom']);
  });

  it('does not fire cancelled timers', async () => {
    const {scheduler, advance} = fakeClock();
    let fired = 0;
    const handle = scheduler.schedule(() => {
      fired += 1;
    }, 500);
    scheduler.cancel(handle);
    advance(1000);
    expect(fired).toBe(0);
  });
});

it('repeated cabinet mounts retain every live scope until disposal without reusing released identities', async () => {
  const runtime = createCompositionRuntime({catalogToken: null, design: testDesign()});
  const root = createMountScope();
  const first = createMountScope();
  const second = createMountScope();
  const third = createMountScope();
  const assistant = {source: 'client', instance_id: 'assistant_a'} as const;
  const cabinet = {source: 'client', instance_id: 'cabinet_a'} as const;
  registerMount(runtime, assistant, root);
  const firstKey = registerMount(runtime, cabinet, first);
  const secondKey = registerMount(runtime, cabinet, second);
  scopeInternalsOf(first).abort();
  releaseMount(runtime, firstKey, first);
  const thirdKey = registerMount(runtime, cabinet, third);
  const oldContext = createUiPluginContext({bridge: {} as never, mount: {owner: cabinet, window_id: 'main', surface_ref: {owner: cabinet, kind: 'surface', local_id: ''}, scope_key: 'kept-draft-scope', placement_ref: null, context_contract: 'ui.empty.v1', generation: 1}, scope: second, design: testDesign(), state: null, catalogToken: null, hostEpoch: null, catalogRevision: null, navigation: {openSurface: async () => {}}});
  expect(new Set([firstKey, secondKey, thirdKey]).size).toBe(3);
  expect(runtime.mounts.get(secondKey)).toBe(second);
  await disposeComposition(runtime);
  expect([root, second, third].every(scope => scope.signal.aborted)).toBe(true);
  expect(oldContext.scope.signal.aborted).toBe(true);
  await expect(oldContext.drafts.save({owner: cabinet, surface: oldContext.mount.surface_ref, context_contract: 'ui.empty.v1', scope_key: 'kept-draft-scope'}, 'late')).rejects.toMatchObject({code: 'scope_disposed'});
});

import {describe, expect, it} from 'vitest';
import {EMPTY, makeCatalog, makeModule, makeRegistry, makeRuntime, backendPlacement, backendSurface, defaultProfile} from './fixtures';
import {applyComposition, buildComposition, resolveSlotCandidates} from '../../front/src/shell/composition';
import type {CompositionRuntime} from '../../front/src/shell/composition';
import {createNavigation} from '../../front/src/shell/navigation';

const surfacePayload = (content: unknown) => ({title: 'T', presentation: 'route', context_contract: EMPTY, content, help_ref: null});
const componentContent = (moduleId: string) => ({type: 'component', module_id: moduleId, export_id: 'main', props_contract: EMPTY, fallback: null});

function expectCode(run: () => unknown, code: string): void {
  try {
    run();
    expect.unreachable();
  } catch (error) {
    expect((error as {code?: string}).code).toBe(code);
  }
}

function runtimeWithSnapshot(modules: Parameters<typeof makeRegistry>[0], catalog: ReturnType<typeof makeCatalog>, profileOverrides: Record<string, unknown> = {}): {runtime: CompositionRuntime; snapshot: ReturnType<typeof buildComposition>} {
  const profile = defaultProfile(profileOverrides as never);
  const registry = makeRegistry(modules, profile);
  const runtime = makeRuntime();
  const snapshot = buildComposition({registry, profile, catalog, generation: 1});
  runtime.snapshot = snapshot;
  runtime.generation = 1;
  return {runtime, snapshot};
}

describe('composition build', () => {
  it('requires a catalog for mixed profiles but composes local owners and navigation without one', async () => {
    expectCode(() => buildComposition({registry: makeRegistry([]), profile: defaultProfile(), catalog: null, generation: 1}), 'catalog_required');
    const profile = defaultProfile({client_instances: [{instance_id: 'c1', module_id: 'm1', config: {}, bindings: {}}], windows: [{window_id: 'main', root_surface: {owner: {source: 'client', instance_id: 'c1'}, kind: 'surface', local_id: 'local'}}], roles: [{role: 'local', providers: [{source: 'client', instance_id: 'c1'}]}]});
    const module = makeModule({moduleId: 'm1', declarations: [{kind: 'ui.surface', local_id: 'local', payload: surfacePayload(componentContent('m1')) as never}]});
    const runtime = makeRuntime();
    const snapshot = await applyComposition(runtime, makeRegistry([module], profile), profile, null);
    expect(snapshot.hostEpoch).toBeNull();
    expect(snapshot.catalogRevision).toBeNull();
    expect(runtime.bridgeOptions.catalogToken).toBeNull();
    expect(snapshot.roleOwners.get('local')).toEqual([{source: 'client', instance_id: 'c1'}]);
    const routes: string[] = [];
    const navigation = createNavigation(runtime, 'main', {} as never, route => routes.push(route.localId));
    expect(await navigation.openSurfaceFor({source: 'client', instance_id: 'c1'}, {kind: 'surface', local_id: 'local'}, {})).toBe('route');
    expect(routes).toEqual(['local']);
    await expect(navigation.openSurfaceFor({source: 'backend', server_id: 'foreign', instance_id: 'backend-main'}, {kind: 'surface', local_id: 'local'}, {})).rejects.toMatchObject({code: 'unknown_surface'});
  });

  it('rejects duplicate surfaces from one owner', () => {
    const catalog = makeCatalog({
      instanceIds: ['backend-main'],
      declarations: [backendSurface('main', surfacePayload(componentContent('m1'))), backendSurface('main', surfacePayload(componentContent('m1')))],
    });
    expectCode(() => buildComposition({registry: makeRegistry([makeModule({moduleId: 'm1'})]), profile: defaultProfile(), catalog, generation: 1}), 'bad_declaration');
  });

  it('rejects client declarations using backend refs', () => {
    const profile = defaultProfile({
      client_instances: [{instance_id: 'c1', module_id: 'm1', config: {}, bindings: {}}],
    });
    const module = makeModule({
      moduleId: 'm1',
      declarations: [{kind: 'ui.surface', local_id: 'bad', payload: surfacePayload({type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'v'}}) as never}],
    });
    const catalog = makeCatalog({instanceIds: ['backend-main']});
    expectCode(() => buildComposition({registry: makeRegistry([module], profile), profile, catalog, generation: 1}), 'bad_declaration');
  });

  it('marks a surface with unknown view ref as unknown_ref', () => {
    const catalog = makeCatalog({instanceIds: ['backend-main'], declarations: [backendSurface('main', surfacePayload({type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'missing'}}))]});
    const {snapshot} = runtimeWithSnapshot([makeModule({moduleId: 'm1'})], catalog);
    expect(snapshot.surfaceErrors.get('backend:primary:backend-main/main')).toBe('unknown_ref');
  });

  it('accepts a backend surface view ref resolved by k_catalog instance_id key', () => {
    const catalog = makeCatalog({
      instanceIds: ['backend-main'],
      declarations: [backendSurface('main', surfacePayload({type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'v'}}))],
      kCatalog: {views: [{instance_id: 'backend-main', local_id: 'v', payload: {}}]},
    });
    const {snapshot} = runtimeWithSnapshot([makeModule({moduleId: 'm1'})], catalog);
    expect(snapshot.surfaceErrors.has('backend:primary:backend-main/main')).toBe(false);
  });

  it('marks a surface with unresolved required slot as empty_required_slot', () => {
    const module = makeModule({moduleId: 'm1', components: {main: {props_contract: EMPTY, slot_ids: ['body']}}, slots: {body: {contract: 'body.v1', multiplicity: 'many', required: true, context_contract: EMPTY}}});
    const catalog = makeCatalog({instanceIds: ['backend-main'], declarations: [backendSurface('main', surfacePayload(componentContent('m1')))]});
    const {snapshot} = runtimeWithSnapshot([module], catalog);
    expect(snapshot.surfaceErrors.get('backend:primary:backend-main/main')).toBe('empty_required_slot');
  });

  it('marks content cycle as content_cycle', () => {
    const module = makeModule({
      moduleId: 'm1',
      components: {main: {props_contract: EMPTY, slot_ids: ['body']}},
      slots: {body: {contract: 'body.v1', multiplicity: 'many', required: false, context_contract: EMPTY}},
    });
    const surfaceContent = {type: 'component', module_id: 'm1', export_id: 'main', props_contract: EMPTY, fallback: null};
    const placementContent = {type: 'component', module_id: 'm1', export_id: 'main', props_contract: EMPTY, fallback: null};
    const catalog = makeCatalog({
      instanceIds: ['backend-main'],
      declarations: [
        backendSurface('main', surfacePayload(surfaceContent)),
        backendPlacement('p1', {target: {role: 'body', slot_id: 'body', contract: 'body.v1', context_contract: EMPTY}, order: 0, content: placementContent, help_ref: null}),
      ],
    });
    const roles = [{role: 'body', providers: [{source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}]}];
    const {snapshot} = runtimeWithSnapshot([module], catalog, {roles});
    expect(snapshot.surfaceErrors.get('backend:primary:backend-main/main')).toBe('content_cycle');
  });

  it('marks one-slot conflict as placement_conflict and resolves with selection', () => {
    const module = makeModule({
      moduleId: 'm1',
      components: {main: {props_contract: EMPTY, slot_ids: ['body']}},
      slots: {body: {contract: 'body.v1', multiplicity: 'one', required: false, context_contract: EMPTY}},
    });
    const placement = (localId: string) => backendPlacement(localId, {target: {role: 'body', slot_id: 'body', contract: 'body.v1', context_contract: EMPTY}, order: 0, content: {type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'v'}}, help_ref: null});
    const catalog = makeCatalog({
      instanceIds: ['backend-main'],
      declarations: [backendSurface('main', surfacePayload(componentContent('m1'))), placement('p1'), placement('p2')],
    });
    const roles = [{role: 'body', providers: [{source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}]}];
    const {runtime, snapshot} = runtimeWithSnapshot([module], catalog, {roles});
    const surface = snapshot.surfaces.get('backend:primary:backend-main/main');
    const def = {contract: 'body.v1', multiplicity: 'one' as const, required: false, context_contract: EMPTY};
    const owner = {source: 'backend' as const, server_id: 'primary', instance_id: 'backend-main'};
    expect(resolveSlotCandidates(snapshot, owner, 'body', def.contract, EMPTY, 'one').status).toBe('conflict');
    const selected = defaultProfile({
      roles,
      selections: [{slot: {owner: {source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}, kind: 'slot', local_id: 'body'}, placement: {owner: {source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}, kind: 'placement', local_id: 'p2'}}],
    } as never);
    const selectedSnapshot = buildComposition({registry: runtime.snapshot!.registry, profile: selected, catalog, generation: 2});
    expect(resolveSlotCandidates(selectedSnapshot, owner, 'body', def.contract, EMPTY, 'one').entries.map(entry => entry.localId)).toEqual(['p2']);
    void surface;
  });

  it('sorts slot candidates by order then owner then local id', () => {
    const placement = (localId: string, order: number) => backendPlacement(localId, {target: {role: 'body', slot_id: 'body', contract: 'body.v1', context_contract: EMPTY}, order, content: {type: 'view_ref', view_ref: {kind: 'cabinet.view', local_id: 'v'}}, help_ref: null});
    const catalog = makeCatalog({
      instanceIds: ['backend-main'],
      declarations: [backendSurface('main', surfacePayload(componentContent('m1'))), placement('b', 1), placement('a', 1), placement('z', 0)],
    });
    const roles = [{role: 'body', providers: [{source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}]}];
    const {snapshot} = runtimeWithSnapshot([makeModule({moduleId: 'm1'})], catalog, {roles});
    const owner = {source: 'backend' as const, server_id: 'primary', instance_id: 'backend-main'};
    const candidates = resolveSlotCandidates(snapshot, owner, 'body', 'body.v1', EMPTY, 'many');
    expect(candidates.entries.map(entry => entry.localId)).toEqual(['z', 'a', 'b']);
  });
});

describe('generation swap', () => {
  it('bumps generation, rebuilds instances and keeps snapshot atomic', async () => {
    const module = makeModule({moduleId: 'm1'});
    const catalog = makeCatalog({instanceIds: ['backend-main'], declarations: [backendSurface('main', surfacePayload(componentContent('m1')))]});
    const registry = makeRegistry([module]);
    const runtime = makeRuntime();
    const first = await applyComposition(runtime, registry, defaultProfile(), catalog);
    expect(first.generation).toBe(1);
    expect(runtime.snapshot).toBe(first);
    expect(runtime.instances.size).toBe(1);
    const second = await applyComposition(runtime, registry, defaultProfile(), catalog);
    expect(second.generation).toBe(2);
    expect(runtime.instances.size).toBe(1);
    expect(runtime.instances.get('backend:primary:backend-main')).toBeDefined();
  });

  it('marks unfinished disposal owners cleanup_failed and blocks reuse until finished', async () => {
    let release: (() => void) | undefined;
    const gate = new Promise<void>(resolve => {
      release = resolve;
    });
    const module = makeModule({
      moduleId: 'm1',
      instance: {state: {}, dispose: () => gate},
    });
    const catalog = makeCatalog({instanceIds: ['backend-main'], declarations: [backendSurface('main', surfacePayload(componentContent('m1')))]});
    const registry = makeRegistry([module]);
    const instantTimeout = {
      now: () => 0,
      schedule: (fn: () => void) => {
        fn();
        return 1;
      },
      cancel: () => {},
    };
    const runtime = makeRuntime('test-token', instantTimeout);
    await applyComposition(runtime, registry, defaultProfile(), catalog);
    const scheduler = {
      now: () => 0,
      schedule: (fn: () => void) => {
        fn();
        return 1;
      },
      cancel: () => {},
    };
    const pending = applyComposition(runtime, registry, defaultProfile(), catalog);
    await new Promise(resolve => setTimeout(resolve, 10));
    release?.();
    await pending.catch(() => undefined);
    expect(runtime.cleanupFailed.has('backend:primary:backend-main')).toBe(true);
    await runtime.cleanupFailed.get('backend:primary:backend-main');
  });
});

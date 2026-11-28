import type {JsonObject, OwnerRef, UiBackendBinding, UiCatalog, UiContent, UiDesign, UiModuleDefinition, UiModuleInstance, UiPlacementPayload, UiQueryPayload, UiSurfacePayload} from '@serafima/ui-sdk';
import {createInstanceScope, EMPTY_CONTEXT_CONTRACT, ownerKey, parseUiPlacementPayload, parseUiQueryPayload, parseUiSurfacePayload, UiSdkError} from '@serafima/ui-sdk';
import type {UiInstanceScopeHost, UiMountScope} from '@serafima/ui-sdk';
import {scopeInternalsOf} from '@serafima/ui-sdk';
import {roleIncludes, resolveRoleOwners} from './roles';
import {ownerMatchesSelector, requiresBackendCatalog, type ClientProfile, type Registry} from './registry';
import {realScheduler, runDisposal, type DisposalUnit, type Scheduler} from './lifecycle';

export type CompositionErrorCode =
  | 'unknown_module'
  | 'unknown_ref'
  | 'props_mismatch'
  | 'content_cycle'
  | 'empty_required_slot'
  | 'placement_conflict'
  | 'bad_declaration';

export class CompositionError extends UiSdkError {
  readonly surfaceKey: string | null;
  constructor(code: CompositionErrorCode, message: string, surfaceKey: string | null = null) {
    super(code, message);
    this.surfaceKey = surfaceKey;
  }
}

export interface SurfaceEntry {
  readonly owner: OwnerRef;
  readonly localId: string;
  readonly payload: UiSurfacePayload;
}

export interface PlacementEntry {
  readonly owner: OwnerRef;
  readonly localId: string;
  readonly payload: UiPlacementPayload;
}

export interface CompositionSnapshot {
  readonly catalog: UiCatalog | null;
  readonly generation: number;
  readonly registry: Registry;
  readonly profile: ClientProfile;
  readonly roleOwners: ReadonlyMap<string, readonly OwnerRef[]>;
  readonly surfaces: ReadonlyMap<string, SurfaceEntry>;
  readonly placements: readonly PlacementEntry[];
  readonly queries: ReadonlyMap<string, UiQueryPayload>;
  readonly views: ReadonlyMap<string, JsonObject>;
  readonly commands: ReadonlyMap<string, JsonObject>;
  readonly settings: ReadonlyMap<string, JsonObject>;
  readonly documents: ReadonlyMap<string, JsonObject>;
  readonly surfaceErrors: ReadonlyMap<string, string>;
  readonly ownerModules: ReadonlyMap<string, string>;
  readonly hostEpoch: string | null;
  readonly catalogRevision: string | null;
}

export function surfaceKey(owner: OwnerRef, localId: string): string {
  return `${ownerKey(owner)}/${localId}`;
}

interface ParsedDeclaration {
  readonly owner: OwnerRef;
  readonly kind: 'ui.surface' | 'ui.placement' | 'ui.query';
  readonly localId: string;
  readonly payload: JsonObject;
}

export function buildComposition(options: {registry: Registry; profile: ClientProfile; catalog: UiCatalog | null; generation: number}): CompositionSnapshot {
  const {registry, profile, catalog, generation} = options;
  if (catalog === null && requiresBackendCatalog(profile)) {
    throw new UiSdkError('catalog_required', 'profile requires a backend catalog');
  }
  const hostEpoch = catalog?.host_epoch ?? null;
  const catalogRevision = catalog?.catalog_revision ?? null;
  const roleOwners = resolveRoleOwners(profile, catalog);
  for (const instance of profile.client_instances) {
    if (!registry.modules.has(instance.module_id)) {
      throw new CompositionError('unknown_module', `profile instance ${instance.instance_id} uses unknown module ${instance.module_id}`);
    }
  }
  const declarations: ParsedDeclaration[] = [];
  for (const instance of profile.client_instances) {
    const module = registry.modules.get(instance.module_id);
    for (const declaration of module?.client_declarations ?? []) {
      declarations.push({owner: {source: 'client', instance_id: instance.instance_id}, kind: declaration.kind, localId: declaration.local_id, payload: declaration.payload as unknown as JsonObject});
    }
  }
  for (const declaration of catalog?.declarations ?? []) {
    declarations.push({
      owner: {source: 'backend', server_id: catalog!.server_id, instance_id: declaration.owner_instance_id},
      kind: declaration.kind,
      localId: declaration.local_id,
      payload: declaration.payload,
    });
  }
  const surfaces = new Map<string, SurfaceEntry>();
  const placements: PlacementEntry[] = [];
  const queries = new Map<string, UiQueryPayload>();
  const seenPlacements = new Set<string>();
  for (const declaration of declarations) {
    const key = `${ownerKey(declaration.owner)}/${declaration.localId}`;
    if (declaration.kind === 'ui.surface') {
      const payload = parseSurface(declaration.payload);
      checkClientRestrictions(declaration, payload.content, payload.help_ref);
      if (surfaces.has(key)) {
        throw new CompositionError('bad_declaration', `duplicate surface ${key}`);
      }
      surfaces.set(key, {owner: declaration.owner, localId: declaration.localId, payload});
    } else if (declaration.kind === 'ui.placement') {
      const payload = parseUiPlacementPayload(declaration.payload);
      checkClientRestrictions(declaration, payload.content, payload.help_ref);
      if (seenPlacements.has(key)) {
        throw new CompositionError('bad_declaration', `duplicate placement ${key}`);
      }
      seenPlacements.add(key);
      placements.push({owner: declaration.owner, localId: declaration.localId, payload});
    } else {
      if (queries.has(key)) {
        throw new CompositionError('bad_declaration', `duplicate query ${key}`);
      }
      queries.set(key, parseUiQueryPayload(declaration.payload));
    }
  }
  const views = kMap(catalog, 'views');
  const commands = kMap(catalog, 'commands');
  const settings = kMap(catalog, 'settings');
  const documents = kMap(catalog, 'documents');
  const partial: CompositionSnapshot = {
    catalog,
    generation,
    registry,
    profile,
    roleOwners,
    surfaces,
    placements,
    queries,
    views,
    commands,
    settings,
    documents,
    surfaceErrors: new Map(),
    ownerModules: new Map(),
    hostEpoch,
    catalogRevision,
  };
  const surfaceErrors = new Map<string, string>();
  const ownerModules = new Map<string, string>();
  for (const [key, surface] of surfaces) {
    const error = validateSurfaceContent(partial, surface, ownerModules);
    if (error) {
      surfaceErrors.set(key, error);
    }
  }
  return {...partial, surfaceErrors, ownerModules};
}

function kMap(catalog: UiCatalog | null, kind: 'views' | 'commands' | 'settings' | 'documents'): Map<string, JsonObject> {
  const map = new Map<string, JsonObject>();
  for (const entry of catalog?.k_catalog[kind] ?? []) {
    const key = `${entry.instance_id}/${entry.local_id}`;
    if (map.has(key)) {
      throw new CompositionError('bad_declaration', `duplicate k_catalog ${kind} ${key}`);
    }
    map.set(key, entry.payload);
  }
  return map;
}

function parseSurface(payload: JsonObject): UiSurfacePayload {
  return parseUiSurfacePayload(JSON.parse(JSON.stringify(payload)) as unknown);
}

function checkClientRestrictions(declaration: ParsedDeclaration, content: UiContent, helpRef: unknown): void {
  if (declaration.owner.source !== 'client') {
    return;
  }
  if (content.type === 'view_ref') {
    throw new CompositionError('bad_declaration', `client declaration ${declaration.localId} may not use backend view_ref`);
  }
  if (content.type === 'action' && content.activate.type === 'command') {
    throw new CompositionError('bad_declaration', `client declaration ${declaration.localId} may not use backend command_ref`);
  }
  if (content.type === 'list') {
    throw new CompositionError('bad_declaration', `client declaration ${declaration.localId} may not declare a list`);
  }
  if (helpRef !== null) {
    throw new CompositionError('bad_declaration', `client declaration ${declaration.localId} may not use help_ref`);
  }
}

export interface SlotCandidates {
  readonly status: 'ok' | 'conflict';
  readonly entries: readonly PlacementEntry[];
}

export function resolveSlotCandidates(snapshot: CompositionSnapshot, owner: OwnerRef, slotId: string, contract: string, contextContract: string, multiplicity: 'one' | 'many'): SlotCandidates {
  const matched = snapshot.placements
    .filter(placement => {
      const target = placement.payload.target;
      return (
        target.slot_id === slotId &&
        target.contract === contract &&
        target.context_contract === contextContract &&
        snapshot.roleOwners.has(target.role) &&
        roleIncludes(snapshot.roleOwners, target.role, placement.owner)
      );
    })
    .sort((a, b) => a.payload.order - b.payload.order || ownerKey(a.owner).localeCompare(ownerKey(b.owner)) || a.localId.localeCompare(b.localId));
  if (multiplicity === 'one' && matched.length > 1) {
    const selection = snapshot.profile.selections.find(
      candidate =>
        candidate.slot.kind === 'slot' &&
        candidate.slot.local_id === slotId &&
        ownerMatchesSelector(owner, candidate.slot.owner),
    );
    if (!selection) {
      return {status: 'conflict', entries: matched};
    }
    const chosen = matched.filter(
      placement =>
        selection.placement.kind === 'placement' &&
        selection.placement.local_id === placement.localId &&
        ownerMatchesSelector(placement.owner, selection.placement.owner),
    );
    if (chosen.length !== 1) {
      return {status: 'conflict', entries: matched};
    }
    return {status: 'ok', entries: chosen};
  }
  return {status: 'ok', entries: matched};
}

function validateSurfaceContent(snapshot: CompositionSnapshot, surface: SurfaceEntry, ownerModules: Map<string, string>): string | null {
  const gray = new Set<string>();
  const black = new Set<string>();
  const walk = (content: UiContent, owner: OwnerRef): string | null => {
    if (content.type === 'component') {
      const module = snapshot.registry.modules.get(content.module_id);
      if (!module) {
        return 'unknown_module';
      }
      const component = module.components[content.export_id];
      if (!component) {
        return 'unknown_module';
      }
      if (component.props_contract !== content.props_contract) {
        return 'props_mismatch';
      }
      const nodeKey = `${ownerKey(owner)}/${content.module_id}/${content.export_id}`;
      if (gray.has(nodeKey)) {
        return 'content_cycle';
      }
      if (black.has(nodeKey)) {
        return null;
      }
      gray.add(nodeKey);
      const moduleId = ownerModules.get(ownerKey(owner));
      if (moduleId === undefined) {
        ownerModules.set(ownerKey(owner), content.module_id);
      }
      for (const [slotId, def] of Object.entries(module.slots)) {
        if (!component.slot_ids.includes(slotId)) {
          continue;
        }
        const candidates = resolveSlotCandidates(snapshot, owner, slotId, def.contract, def.context_contract, def.multiplicity);
        if (candidates.status === 'conflict') {
          return 'placement_conflict';
        }
        if (def.required && candidates.entries.length === 0) {
          return 'empty_required_slot';
        }
        for (const entry of candidates.entries) {
          const error = walk(entry.payload.content, entry.owner);
          if (error) {
            return error;
          }
        }
      }
      gray.delete(nodeKey);
      black.add(nodeKey);
      return null;
    }

    if (content.type === 'view_ref') {
      return snapshot.views.has(`${owner.instance_id}/${content.view_ref.local_id}`) ? null : 'unknown_ref';
    }
    if (content.type === 'list') {
      return snapshot.queries.has(`${ownerKey(owner)}/${content.query_id}`) ? null : 'unknown_ref';
    }
    if (content.activate.type === 'command') {
      return snapshot.commands.has(`${owner.instance_id}/${content.activate.command_ref.local_id}`) ? null : 'unknown_ref';
    }
    return snapshot.surfaces.has(surfaceKey(owner, content.activate.surface_ref.local_id)) ? null : 'unknown_ref';
  };
  const contentError = walk(surface.payload.content, surface.owner);
  if (contentError) {
    return contentError;
  }
  const help = surface.payload.help_ref;
  if (help && !snapshot.documents.has(`${surface.owner.instance_id}/${help.local_id}`)) {
    return 'unknown_ref';
  }
  return null;
}

export interface InstanceEntry {
  readonly instance: UiModuleInstance;
  readonly scope: UiInstanceScopeHost;
  readonly owner: OwnerRef;
}

export interface CompositionRuntime {
  snapshot: CompositionSnapshot | null;
  generation: number;
  nextMountId: number;
  instances: Map<string, InstanceEntry>;
  mounts: Map<string, UiMountScope>;
  mountOwners: Map<string, string>;
  cleanupFailed: Map<string, Promise<void>>;
  readonly design: UiDesign;
  readonly bridgeOptions: {catalogToken: string | null; scheduler: Scheduler};
}

export function createCompositionRuntime(options: {catalogToken: string | null; design: UiDesign; scheduler?: Scheduler}): CompositionRuntime {
  return {
    snapshot: null,
    generation: 0,
    nextMountId: 0,
    instances: new Map(),
    mounts: new Map(),
    mountOwners: new Map(),
    cleanupFailed: new Map(),
    design: options.design,
    bridgeOptions: {catalogToken: options.catalogToken, scheduler: options.scheduler ?? realScheduler},
  };
}

export async function applyComposition(runtime: CompositionRuntime, registry: Registry, profile: ClientProfile, catalog: UiCatalog | null): Promise<CompositionSnapshot> {
  const snapshot = buildComposition({registry, profile, catalog, generation: runtime.generation + 1});
  const nextInstances = new Map<string, InstanceEntry>();
  for (const [key, moduleId] of snapshot.ownerModules) {
    const owner = ownerFromKey(snapshot, key);
    const pending = runtime.cleanupFailed.get(key);
    if (pending) {
      await pending;
    }
    nextInstances.set(key, await createInstanceFor(runtime, snapshot, owner, moduleId));
  }
  await disposeComposition(runtime);
  runtime.bridgeOptions.catalogToken = snapshot.catalogRevision;
  runtime.snapshot = snapshot;
  runtime.instances = nextInstances;
  runtime.generation = snapshot.generation;
  return snapshot;
}


export async function disposeComposition(runtime: CompositionRuntime): Promise<void> {
  const units: DisposalUnit[] = [];
  for (const [mountKey, scope] of runtime.mounts) {
    const internals = scopeInternalsOf(scope);
    internals.abort();
    const callbacks = internals.callbacks.slice();
    internals.callbacks.length = 0;
    units.push({key: runtime.mountOwners.get(mountKey) ?? mountKey, run: async () => {
      for (const callback of callbacks) {
        await callback();
      }
    }});
  }
  runtime.mounts.clear();
  runtime.mountOwners.clear();
  for (const [key, entry] of runtime.instances) {
    entry.scope.abort();
    const callbacks = entry.scope.takeCallbacks();
    const instance = entry.instance;
    units.push({key, run: async () => {
      await instance.dispose();
      for (const callback of callbacks) {
        await callback();
      }
    }});
  }
  const outcome = await runDisposal(units, runtime.bridgeOptions.scheduler);
  for (const key of outcome.failed) {
    runtime.cleanupFailed.set(key, outcome.settled);
  }
}

function ownerFromKey(snapshot: CompositionSnapshot, key: string): OwnerRef {
  if (key.startsWith('client:')) {
    return {source: 'client', instance_id: key.slice('client:'.length)};
  }
  const rest = key.slice('backend:'.length);
  const separator = rest.indexOf(':');
  return {source: 'backend', server_id: rest.slice(0, separator), instance_id: rest.slice(separator + 1)};
}

async function createInstanceFor(runtime: CompositionRuntime, snapshot: CompositionSnapshot, owner: OwnerRef, moduleId: string): Promise<InstanceEntry> {
  const module: UiModuleDefinition = snapshot.registry.modules.get(moduleId)!;
  const scope = createInstanceScope();
  const profile = owner.source === 'client' ? snapshot.profile.client_instances.find(candidate => candidate.instance_id === owner.instance_id) : undefined;
  const bindings: Readonly<Record<string, UiBackendBinding>> = profile?.bindings ?? {};
  const config = profile?.config ?? {};
  const instance = await module.createInstance({owner, config, design: runtime.design, bindings, scope});
  return {instance, scope, owner};
}

export function instanceOf(runtime: CompositionRuntime, owner: OwnerRef): UiModuleInstance {
  const key = ownerKey(owner);
  const entry = runtime.instances.get(key);
  if (!entry) {
    throw new UiSdkError('no_instance', `no instance for ${key}`);
  }
  return entry.instance;
}

export function registerMount(runtime: CompositionRuntime, owner: OwnerRef, scope: UiMountScope): string {
  const mountKey = `${ownerKey(owner)}/${runtime.nextMountId++}`;
  runtime.mounts.set(mountKey, scope);
  runtime.mountOwners.set(mountKey, ownerKey(owner));
  return mountKey;
}

export function releaseMount(runtime: CompositionRuntime, mountKey: string, scope: UiMountScope): void {
  if (runtime.mounts.get(mountKey) !== scope) {
    return;
  }
  runtime.mounts.delete(mountKey);
  runtime.mountOwners.delete(mountKey);
}

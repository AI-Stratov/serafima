import type {OwnerRef, UiBackendBinding, UiModuleDefinition} from '@serafima/ui-sdk';
import {EMPTY_CONTEXT_CONTRACT, UiSdkError} from '@serafima/ui-sdk';

export interface UiSelectorOwner {
  readonly source: 'client';
  readonly instance_id: string;
}

export interface UiSelectorOwnerBackend {
  readonly source: 'backend';
  readonly endpoint: 'primary';
  readonly instance_id: string;
}

export type UiSelectorOwnerRef = UiSelectorOwner | UiSelectorOwnerBackend;

export interface UiSelector {
  readonly owner: UiSelectorOwnerRef;
  readonly kind: 'slot' | 'surface' | 'placement';
  readonly local_id: string;
}

export interface ClientProfileInstance {
  readonly instance_id: string;
  readonly module_id: string;
  readonly config: JsonProfileValue;
  readonly bindings: Readonly<Record<string, UiBackendBinding>>;
}

export type JsonProfileValue = null | boolean | number | string | readonly JsonProfileValue[] | {readonly [key: string]: JsonProfileValue};

export interface ClientProfileWindow {
  readonly window_id: string;
  readonly root_surface: UiSelector;
}

export interface ClientProfileRole {
  readonly role: string;
  readonly providers: readonly UiSelectorOwnerRef[];
  readonly surfaces?: readonly string[];
}

export interface ClientProfileSelection {
  readonly slot: UiSelector;
  readonly placement: UiSelector;
}

export interface ClientProfile {
  readonly version: number;
  readonly client_instances: readonly ClientProfileInstance[];
  readonly windows: readonly ClientProfileWindow[];
  readonly roles: readonly ClientProfileRole[];
  readonly selections: readonly ClientProfileSelection[];
}

export function requiresBackendCatalog(profile: ClientProfile): boolean {
  return profile.client_instances.some(instance => Object.keys(instance.bindings).length > 0)
    || profile.windows.some(window => window.root_surface.owner.source === 'backend')
    || profile.roles.some(role => role.providers.some(provider => provider.source === 'backend'))
    || profile.selections.some(selection => selection.slot.owner.source === 'backend' || selection.placement.owner.source === 'backend');
}

function profileFields(value: unknown, names: readonly string[], code: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new UiSdkError(code, 'expected object');
  }
  const record = value as Record<string, unknown>;
  const present = new Set(Object.keys(record));
  for (const name of names) {
    if (!present.has(name)) {
      throw new UiSdkError(code, 'missing field ' + name);
    }
  }
  for (const name of Object.keys(record)) {
    if (!names.includes(name)) {
      throw new UiSdkError(code, 'unexpected field ' + name);
    }
  }
  return record;
}

function profileId(value: unknown, code: string): string {
  if (typeof value !== 'string' || value.length === 0) {
    throw new UiSdkError(code, 'expected non-empty string');
  }
  return value;
}

function profileJson(value: unknown, code: string): JsonProfileValue {
  try {
    return JSON.parse(JSON.stringify(value)) as JsonProfileValue;
  } catch {
    throw new UiSdkError(code, 'value must be JSON');
  }
}

function profileList(value: unknown, code: string): unknown[] {
  if (!Array.isArray(value)) {
    throw new UiSdkError(code, 'expected array');
  }
  return value;
}

export function parseUiSelectorOwner(value: unknown, code: string): UiSelectorOwnerRef {
  const source = typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>)['source'] : undefined;
  if (source === 'client') {
    const rest = profileFields(value, ['source', 'instance_id'], code);
    return {source: 'client', instance_id: profileId(rest['instance_id'], code)};
  }
  if (source === 'backend') {
    const rest = profileFields(value, ['source', 'endpoint', 'instance_id'], code);
    if (rest['endpoint'] !== 'primary') {
      throw new UiSdkError(code, 'backend endpoint must be primary');
    }
    return {source: 'backend', endpoint: 'primary', instance_id: profileId(rest['instance_id'], code)};
  }
  throw new UiSdkError(code, 'unknown owner source');
}

export function parseUiSelector(value: unknown, code: string): UiSelector {
  const record = profileFields(value, ['owner', 'kind', 'local_id'], code);
  const kind = record['kind'];
  if (kind !== 'slot' && kind !== 'surface' && kind !== 'placement') {
    throw new UiSdkError(code, 'unknown selector kind');
  }
  return {owner: parseUiSelectorOwner(record['owner'], code), kind, local_id: profileId(record['local_id'], code)};
}

export function parseClientProfile(value: unknown): ClientProfile {
  const record = profileFields(value, ['version', 'client_instances', 'windows', 'roles', 'selections'], 'bad_profile');
  if (record['version'] !== 1) {
    throw new UiSdkError('bad_profile', 'profile version must be 1');
  }
  const instances = profileList(record['client_instances'], 'bad_profile').map(item => {
    const fields = profileFields(item, ['instance_id', 'module_id', 'config', 'bindings'], 'bad_profile');

    const bindingsRaw = fields['bindings'];
    if (typeof bindingsRaw !== 'object' || bindingsRaw === null || Array.isArray(bindingsRaw)) {
      throw new UiSdkError('bad_profile', 'bindings must be an object');
    }
    const parsedBindings: Record<string, UiBackendBinding> = {};
    for (const [alias, binding] of Object.entries(bindingsRaw as Record<string, unknown>)) {
      const bindingFields = profileFields(binding, ['endpoint', 'instance_id'], 'bad_profile');
      if (bindingFields['endpoint'] !== 'primary') {
        throw new UiSdkError('bad_profile', 'binding endpoint must be primary');
      }
      parsedBindings[alias] = {endpoint: 'primary', instance_id: profileId(bindingFields['instance_id'], 'bad_profile')};
    }
    return {
      instance_id: profileId(fields['instance_id'], 'bad_profile'),
      module_id: profileId(fields['module_id'], 'bad_profile'),
      config: profileJson(fields['config'], 'bad_profile'),
      bindings: parsedBindings,
    };
  });
  const windows = profileList(record['windows'], 'bad_profile').map(item => {
    const fields = profileFields(item, ['window_id', 'root_surface'], 'bad_profile');
    return {window_id: profileId(fields['window_id'], 'bad_profile'), root_surface: parseUiSelector(fields['root_surface'], 'bad_profile')};
  });
  const roles = profileList(record['roles'], 'bad_profile').map(item => {
    const withSurfaces = typeof item === 'object' && item !== null && Object.hasOwn(item, 'surfaces');
    const fields = profileFields(item, withSurfaces ? ['role', 'providers', 'surfaces'] : ['role', 'providers'], 'bad_profile');
    const role = profileId(fields['role'], 'bad_profile');
    const surfaces = withSurfaces ? profileList(fields['surfaces'], 'bad_profile').map(value => profileId(value, 'bad_profile')) : undefined;
    if (surfaces && (!['frame', 'settings'].includes(role) || surfaces.length === 0 || surfaces.length > 32 || new Set(surfaces).size !== surfaces.length)) throw new UiSdkError('bad_profile', 'invalid navigation surface selectors');
    return {
      role,
      providers: profileList(fields['providers'], 'bad_profile').map(provider => parseUiSelectorOwner(provider, 'bad_profile')),
      ...(surfaces ? {surfaces} : {}),
    };
  });
  const selections = profileList(record['selections'], 'bad_profile').map(item => {
    const fields = profileFields(item, ['slot', 'placement'], 'bad_profile');
    return {slot: parseUiSelector(fields['slot'], 'bad_profile'), placement: parseUiSelector(fields['placement'], 'bad_profile')};
  });
  const seenInstances = new Set<string>();
  for (const instance of instances) {
    if (seenInstances.has(instance.instance_id)) {
      throw new UiSdkError('bad_profile', 'duplicate client instance_id');
    }
    seenInstances.add(instance.instance_id);
  }
  const seenWindows = new Set<string>();
  for (const window of windows) {
    if (seenWindows.has(window.window_id)) {
      throw new UiSdkError('bad_profile', 'duplicate window_id');
    }
    seenWindows.add(window.window_id);
  }
  const seenRoles = new Set<string>();
  for (const role of roles) {
    if (seenRoles.has(role.role)) {
      throw new UiSdkError('bad_profile', 'duplicate role');
    }
    seenRoles.add(role.role);
    const seenProviders = new Set<string>();
    for (const provider of role.providers) {
      const key = provider.source === 'client' ? `client:${provider.instance_id}` : `backend:${provider.instance_id}`;
      if (seenProviders.has(key)) {
        throw new UiSdkError('bad_profile', 'duplicate role provider');
      }
      seenProviders.add(key);
    }
  }
  const seenSelections = new Set<string>();
  for (const selection of selections) {
    const key = `${selection.slot.owner.source}:${selection.slot.kind}:${selection.slot.local_id}`;
    if (seenSelections.has(key)) {
      throw new UiSdkError('bad_profile', 'duplicate selection');
    }
    seenSelections.add(key);
  }
  return {version: 1, client_instances: instances, windows, roles, selections};
}

export interface Registry {
  readonly modules: ReadonlyMap<string, UiModuleDefinition>;
  readonly contextProviders: ReadonlyMap<string, string>;
  readonly profile: ClientProfile;
}

export type RegistryErrorCode =
  | 'unsupported_ui_api'
  | 'duplicate_module'
  | 'unlisted_slot'
  | 'duplicate_provider'
  | 'missing_provider'
  | 'provider_mismatch'
  | 'module_cycle'
  | 'sdk_contract'
  | 'unknown_module'
  | 'bad_declaration';

export class RegistryError extends UiSdkError {
  readonly detail: string;
  constructor(code: RegistryErrorCode, detail: string) {
    super(code, detail);
    this.detail = detail;
  }
}

export function buildRegistry(modules: readonly UiModuleDefinition[], profile: ClientProfile): Registry {
  const map = new Map<string, UiModuleDefinition>();
  for (const module of modules) {
    if (module.ui_api !== '1') {
      throw new RegistryError('unsupported_ui_api', `module ${module.module_id} uses unsupported ui_api ${module.ui_api}`);
    }
    if (map.has(module.module_id)) {
      throw new RegistryError('duplicate_module', `module ${module.module_id} registered twice`);
    }
    map.set(module.module_id, module);
  }
  return finishRegistry(map, profile);
}

function finishRegistry(modules: Map<string, UiModuleDefinition>, profile: ClientProfile): Registry {
  const contextProviders = new Map<string, string>();
  for (const module of sortedModules(modules)) {
    for (const contract of Object.keys(module.contexts)) {
      if (contract === EMPTY_CONTEXT_CONTRACT) {
        throw new RegistryError('sdk_contract', `${module.module_id} may not provide ${EMPTY_CONTEXT_CONTRACT}`);
      }
      const owner = contextProviders.get(contract);
      if (owner !== undefined) {
        throw new RegistryError('duplicate_provider', `contract ${contract} provided by ${owner} and ${module.module_id}`);
      }
      contextProviders.set(contract, module.module_id);
    }
    for (const [exportId, component] of Object.entries(module.components)) {
      for (const slotId of component.slot_ids) {
        if (module.slots[slotId] === undefined) {
          throw new RegistryError('unlisted_slot', `${module.module_id}/${exportId} mounts undeclared slot ${slotId}`);
        }
      }
    }
  }
  const edges = new Map<string, Set<string>>();
  for (const module of modules.values()) {
    for (const [contract, providerId] of Object.entries(module.context_requires)) {
      const provider = modules.get(providerId);
      if (!provider) {
        throw new RegistryError('missing_provider', `module ${module.module_id} requires unknown module ${providerId}`);
      }
      if (provider.contexts[contract] === undefined) {
        throw new RegistryError('provider_mismatch', `module ${providerId} does not provide ${contract}`);
      }
      const edgesOf = edges.get(module.module_id) ?? new Set<string>();
      edgesOf.add(providerId);
      edges.set(module.module_id, edgesOf);
    }
  }
  detectModuleCycle(edges);
  for (const instance of profile.client_instances) {
    if (!modules.has(instance.module_id)) {
      throw new RegistryError('unknown_module', `profile instance ${instance.instance_id} uses unknown module ${instance.module_id}`);
    }
  }
  for (const module of modules.values()) {
    const seen = new Set<string>();
    for (const declaration of module.client_declarations) {
      const key = `${declaration.kind}/${declaration.local_id}`;
      if (seen.has(key)) {
        throw new RegistryError('bad_declaration', `duplicate local_id ${key} in ${module.module_id}`);
      }
      seen.add(key);
    }
  }
  return {modules, contextProviders, profile};
}

function sortedModules(modules: Map<string, UiModuleDefinition>): UiModuleDefinition[] {
  return [...modules.values()].sort((a, b) => (a.module_id < b.module_id ? -1 : a.module_id > b.module_id ? 1 : 0));
}

function detectModuleCycle(edges: Map<string, Set<string>>): void {
  const state = new Map<string, number>();
  const stack: string[] = [];
  const visit = (node: string): void => {
    const stateOf = state.get(node);
    if (stateOf === 1) {
      throw new RegistryError('module_cycle', `context_requires cycle at ${[...stack, node].join(' -> ')}`);
    }
    if (stateOf === 2) {
      return;
    }
    state.set(node, 1);
    stack.push(node);
    for (const next of edges.get(node) ?? []) {
      visit(next);
    }
    stack.pop();
    state.set(node, 2);
  };
  for (const node of edges.keys()) {
    visit(node);
  }
}

export function ownerMatchesSelector(owner: OwnerRef, selector: UiSelectorOwnerRef): boolean {
  if (selector.source === 'client') {
    return owner.source === 'client' && owner.instance_id === selector.instance_id;
  }
  return owner.source === 'backend' && owner.instance_id === selector.instance_id;
}

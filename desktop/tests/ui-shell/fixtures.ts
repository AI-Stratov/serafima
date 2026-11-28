import {defineComponent, h} from 'vue';
import type {OwnerRef, UiCatalog, UiCatalogDeclaration, UiKCatalog, UiModuleDefinition, UiModuleInstance} from '@serafima/ui-sdk';
import {defineUiModule} from '@serafima/ui-sdk';
import {buildRegistry, parseClientProfile, type ClientProfile, type Registry} from '../../front/src/shell/registry';
import {createCompositionRuntime, type CompositionRuntime} from '../../front/src/shell/composition';

export const EMPTY = 'ui.empty.v1';
export const TEXT = 'text.v1';

export const stubComponent = (propsContract: string, slotIds: readonly string[] = []) =>
  defineComponent({props: {context: {type: Object, required: false, default: () => ({})}}, setup: props => () => props ? null : null});

export interface ModuleOptions {
  readonly moduleId: string;
  readonly components?: Readonly<Record<string, {props_contract: string; slot_ids: readonly string[]}>>;
  readonly slots?: Readonly<Record<string, {contract: string; multiplicity: 'one' | 'many'; required: boolean; context_contract: string}>>;
  readonly contexts?: Readonly<Record<string, (value: unknown) => never>>;
  readonly contextRequires?: Readonly<Record<string, string>>;
  readonly declarations?: UiModuleDefinition['client_declarations'];
  readonly instance?: UiModuleInstance;
  readonly onInstance?: (ctx: {owner: OwnerRef}) => void;
}

export function makeModule(options: ModuleOptions): UiModuleDefinition {
  const components = Object.fromEntries(
    Object.entries(options.components ?? {main: {props_contract: EMPTY, slot_ids: []}}).map(([id, spec]) => [id, {component: stubComponent(spec.props_contract, spec.slot_ids), props_contract: spec.props_contract, slot_ids: spec.slot_ids}]),
  );
  return defineUiModule({
    ui_api: '1',
    module_id: options.moduleId,
    components,
    slots: options.slots ?? {},
    contexts: options.contexts ?? {},
    context_requires: options.contextRequires ?? {},
    client_declarations: options.declarations ?? [],
    createInstance: ctx => {
      options.onInstance?.(ctx);
      return Promise.resolve(options.instance ?? {state: {}, dispose: () => Promise.resolve()});
    },
  });
}

export function makeCatalog(options: {
  serverId?: string;
  instanceIds?: readonly string[];
  declarations?: readonly UiCatalogDeclaration[];
  kCatalog?: Partial<UiKCatalog>;
} = {}): UiCatalog {
  return {
    ui_api: '1',
    server_id: options.serverId ?? 'primary',
    host_epoch: 'epoch-1',
    catalog_revision: 'rev-1',
    ui_catalog_revision: 'urev-1',
    instance_ids: [...(options.instanceIds ?? [])],
    declarations: [...(options.declarations ?? [])],
    k_catalog: {views: [], commands: [], settings: [], documents: [], ...options.kCatalog},
    ui_queries: [],
    command_definitions: [],
    help_targets: [],
    diagnostics: [],
  };
}

export const backendSurface = (localId: string, payload: unknown): UiCatalogDeclaration => ({
  owner_instance_id: 'backend-main',
  kind: 'ui.surface',
  local_id: localId,
  payload: payload as UiCatalogDeclaration['payload'],
});

export const backendPlacement = (localId: string, payload: unknown): UiCatalogDeclaration => ({
  owner_instance_id: 'backend-main',
  kind: 'ui.placement',
  local_id: localId,
  payload: payload as UiCatalogDeclaration['payload'],
});

export function defaultProfile(overrides: Partial<ClientProfile> = {}): ClientProfile {
  return parseClientProfile({
    version: 1,
    client_instances: [],
    windows: [{window_id: 'main', root_surface: {owner: {source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}, kind: 'surface', local_id: 'main'}}],
    roles: [],
    selections: [],
    ...overrides,
  });
}

export function makeRegistry(modules: readonly UiModuleDefinition[], profile: ClientProfile = defaultProfile()): Registry {
  return buildRegistry(modules, profile);
}

export function makeRuntime(catalogToken = 'test-token', scheduler?: ConstructorParameters<typeof Object>[0]): CompositionRuntime {
  return createCompositionRuntime({catalogToken, design: testDesignOf(), scheduler: scheduler as never});
}

function testDesignOf() {
  return {
    tokens: {},
    components: {Button: stubComponent(EMPTY, []), Field: stubComponent(EMPTY, []), Card: stubComponent(EMPTY, []), Status: stubComponent(EMPTY, []), MenuItem: stubComponent(EMPTY, [])},
  };
}

export const hStub = h;

import {defineComponent, h} from 'vue';
import type {JsonObject, UiBridge, UiCatalog, UiCatalogDeclaration, UiCommandStatus, UiDocsReadInput, UiModuleDefinition} from '@serafima/ui-sdk';
import {applyComposition, createCompositionRuntime, type CompositionRuntime} from '../../front/src/shell/composition';
import {defaultProfile, makeModule, makeRegistry} from './fixtures';
import {createNavigation, type ShellRoute} from '../../front/src/shell/navigation';
import {mountSurfaceContent, type ShellMountOptions} from '../../front/src/shell/mount';
import {productDesign} from '../../front/src/shell/design';

export interface FakeBridgeCalls {
  readonly queries: Array<{queryId: string; input: JsonObject; binding?: string}>;
  readonly commands: Array<{commandId: string; input: JsonObject; revision: string | null; binding?: string}>;
  readonly docs: UiDocsReadInput[];
}

const primaryBinding = (ctx: unknown): string | undefined =>
  (ctx as {binding?: {instance_id?: string} | null} | null | undefined)?.binding?.instance_id ?? undefined;

const doneStatus: UiCommandStatus = {operation_id: 'op-1', status: 'known', receipt: null, error: null};

export function fakeBridge(calls: FakeBridgeCalls, responses: {catalog?: unknown; query?: unknown; commandStatus?: unknown; doc?: unknown} = {}): UiBridge {
  return {
    catalogGet: () =>
      responses.catalog !== undefined
        ? Promise.resolve(responses.catalog as UiCatalog)
        : Promise.reject(new Error('not used in this test')),
    query: (ctx, queryId, input) => {
      calls.queries.push({queryId, input, binding: primaryBinding(ctx)});
      return Promise.resolve((responses.query ?? {}) as JsonObject);
    },
    command: (ctx, commandId, input, revision) => {
      calls.commands.push({commandId, input, revision, binding: primaryBinding(ctx)});
      return Promise.resolve((responses.commandStatus ?? doneStatus) as UiCommandStatus);
    },
    commandStatus: () => Promise.resolve(doneStatus),
    retryCommand: () => Promise.resolve(doneStatus),
    docsRead: (_ctx, input) => {
      calls.docs.push(input);
      return Promise.resolve((responses.doc ?? {title: 'Doc', summary: 'Как пользоваться'}) as JsonObject);
    },
    draftRead: () => Promise.resolve(null),
    draftSave: () => Promise.resolve(),
    draftDelete: () => Promise.resolve(),
    openSurface: () => Promise.resolve(),
  };
}

export async function makeEnv(options: {
  calls: FakeBridgeCalls;
  modules?: readonly UiModuleDefinition[];
  declarations?: readonly UiCatalogDeclaration[];
  instanceIds?: readonly string[];
  views?: ReadonlyArray<{instance_id: string; local_id: string; payload: JsonObject}>;
  responses?: {query?: unknown; doc?: unknown};
  profileOverrides?: Record<string, unknown>;
  onRoute?: (route: ShellRoute) => void;
}): Promise<{env: ShellMountOptions; runtime: CompositionRuntime}> {
  const catalog: UiCatalog = {
    ui_api: '1',
    server_id: 'primary',
    host_epoch: 'epoch-1',
    catalog_revision: 'rev-1',
    ui_catalog_revision: 'urev-1',
    instance_ids: options.instanceIds ?? ['backend-main'],
    declarations: options.declarations ?? [],
    k_catalog: {views: options.views ?? [], commands: [], settings: [], documents: []},
    ui_queries: [],
    command_definitions: [],
    help_targets: [],
    diagnostics: [],
  };
  const modules = options.modules ?? [makeModule({moduleId: 'm1'})];
  const profile = defaultProfile(options.profileOverrides as never);
  const runtime = createCompositionRuntime({catalogToken: 'test-token', design: productDesign()});
  await applyComposition(runtime, makeRegistry(modules, profile), profile, catalog);
  const bridge = fakeBridge(options.calls, options.responses);
  const navigation = createNavigation(runtime, 'main', bridge, options.onRoute ?? (() => {}));
  return {env: {runtime, windowId: 'main', bridge, navigation}, runtime};
}

export function mountSurface(env: ShellMountOptions, surfaceLocalId: string, context: JsonObject = {}) {
  return defineComponent({
    setup() {
      return () => {
        const snapshot = env.runtime.snapshot;
        if (!snapshot) {
          throw new Error('no snapshot');
        }
        for (const surface of snapshot.surfaces.values()) {
          if (surface.localId === surfaceLocalId) {
            return h('div', {id: 'mount-root'}, [mountSurfaceContent(env, surface, context)]);
          }
        }
        return h('p', ['surface not found']);
      };
    },
  });
}

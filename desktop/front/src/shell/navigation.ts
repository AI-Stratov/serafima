import type {UiBridgeContext, UiBridgeOpenRequest, JsonValue, LocalUiRef, OwnerRef, UiBridge, UiNavigation} from '@serafima/ui-sdk';
import {EMPTY_CONTEXT_CONTRACT, parseEmptyContext, UiSdkError} from '@serafima/ui-sdk';
import {surfaceKey, type CompositionRuntime} from './composition';

export interface ShellRoute {
  readonly owner: OwnerRef;
  readonly localId: string;
  readonly title: string;
  readonly context: JsonValue;
  readonly generation: number;
}

export interface ShellNavigation {
  openSurfaceFor(owner: OwnerRef, ref: LocalUiRef, context: JsonValue): Promise<'route' | 'window'>;
  snapshot?: UiNavigation['snapshot'];
  subscribe?: UiNavigation['subscribe'];
  openEntry?: UiNavigation['openEntry'];
  pin?: UiNavigation['pin'];
}

export function createNavigation(runtime: CompositionRuntime, windowId: string, bridge: UiBridge, onRoute: (route: ShellRoute) => void): ShellNavigation {
  const openSurfaceFor = async (owner: OwnerRef, ref: LocalUiRef, context: JsonValue): Promise<'route' | 'window'> => {
    const snapshot = runtime.snapshot;
    if (!snapshot) {
      throw new UiSdkError('no_composition', 'navigation before first composition');
    }
    if (ref.kind !== 'surface') {
      throw new UiSdkError('unknown_surface', 'navigation target must be kind surface');
    }
    const entry = snapshot.surfaces.get(surfaceKey(owner, ref.local_id));
    if (!entry) {
      throw new UiSdkError('unknown_surface', `surface ${ref.local_id} is not declared by this owner`);
    }
    const contract = entry.payload.context_contract;
    if (contract === EMPTY_CONTEXT_CONTRACT) {
      parseEmptyContext(context);
    }
    if (entry.payload.presentation === 'window') {
      const surface = {owner, kind: 'surface' as const, local_id: ref.local_id};
      const ctx = {
        owner,
        binding: null,
        window_id: windowId,
        surface_ref: surface,
        placement_ref: null,
        scope_key: `${windowId}:${snapshot.generation}:${ref.local_id}`,
        context_contract: contract,
        generation: snapshot.generation,
        catalog_token: runtime.bridgeOptions.catalogToken,
      };
      const request: UiBridgeOpenRequest = {surface, context};
      await bridge.openSurface(ctx, request);
      return 'window';
    }
    onRoute({owner, localId: ref.local_id, title: entry.payload.title, context, generation: snapshot.generation});
    return 'route';
  };
  return {openSurfaceFor};
}

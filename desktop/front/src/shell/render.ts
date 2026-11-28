import type {BindingMap, JsonObject, OwnerRef, UiActivate, UiBridge, UiBridgeContext, UiDesign, UiRef} from '@serafima/ui-sdk';
import {resolveBinding, UiSdkError} from '@serafima/ui-sdk';
import type {ShellNavigation} from './navigation';
import type {CompositionRuntime} from './composition';

export interface ShellMountEnv {
  readonly runtime: CompositionRuntime;
  readonly windowId: string;
  readonly bridge: UiBridge;
  readonly navigation: ShellNavigation;
}

export function bridgeContext(
  options: ShellMountEnv,
  owner: OwnerRef,
  surfaceRef: UiRef,
  placementLocalId: string | null,
  contextContract: string,
): UiBridgeContext {
  const snapshot = options.runtime.snapshot;
  if (!snapshot) {
    throw new UiSdkError('no_composition', 'render before first composition');
  }
  return {
    owner,
    binding: owner.source === 'backend' ? {endpoint: 'primary', instance_id: owner.instance_id} : null,
    window_id: options.windowId,
    surface_ref: surfaceRef,
    placement_ref: placementLocalId ? {owner, kind: 'placement', local_id: placementLocalId} : null,
    scope_key: `${options.windowId}:${snapshot.generation}:${surfaceRef.local_id}:${placementLocalId ?? '-'}`,
    context_contract: contextContract,
    generation: snapshot.generation,
    catalog_token: options.runtime.bridgeOptions.catalogToken,
  };
}

export type BindingSources = {readonly context: JsonObject; readonly row?: JsonObject; readonly form?: JsonObject};

export function resolveInputs(inputs: BindingMap, sources: BindingSources): JsonObject | null {
  const resolved: Record<string, unknown> = {};
  for (const [name, binding] of Object.entries(inputs)) {
    const outcome = resolveBinding(binding, sources as Readonly<Record<string, JsonObject>>);
    if (!outcome.ok) {
      return null;
    }
    resolved[name] = outcome.value;
  }
  return resolved as JsonObject;
}

export async function executeActivate(env: ShellMountEnv, ctx: UiBridgeContext, activate: UiActivate, sources: BindingSources): Promise<void> {
  if (activate.type === 'navigate') {
    await env.navigation.openSurfaceFor(ctx.owner, {kind: 'surface', local_id: activate.surface_ref.local_id}, {});
    return;
  }
  const input = resolveInputs(activate.inputs, sources);
  if (input === null) {
    throw new UiSdkError('bad_binding', 'action inputs cannot be resolved');
  }
  await env.bridge.command(ctx, activate.command_ref.local_id, input, null);
}

export function designOf(env: ShellMountEnv): UiDesign {
  return env.runtime.design;
}

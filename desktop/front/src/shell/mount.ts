import {defineComponent, Fragment, h, isVNode, onUnmounted, provide, shallowRef, type PropType, type ShallowRef, type VNode, type VNodeChild} from 'vue';
import type {JsonObject, OwnerRef, SlotDefinition, UiBridge, UiCapturedMount, UiContent, UiHelpRef, UiModuleDefinition, UiMountFrame, UiMountScope, UiRef, UiSlotHost} from '@serafima/ui-sdk';
import {createMountScope, createUiPluginContext, scopeInternalsOf, UiSdkError, UI_CONTEXT_KEY, UI_MOUNT_FRAME_KEY, UI_SLOT_HOST_KEY, UI_ROUTE_HOST_KEY, ownerKey, type UiRouteHost} from '@serafima/ui-sdk';
import {registerMount, releaseMount, resolveSlotCandidates, surfaceKey, type CompositionRuntime, type SurfaceEntry} from './composition';
import type {ShellNavigation} from './navigation';
import {bridgeContext, type ShellMountEnv} from './render';
import Unavailable from './Unavailable.vue';
import Action from './render/Action.vue';
import FormView, {type FormViewPayload} from './render/FormView.vue';
import ListView from './render/ListView.vue';
import HelpView from './render/HelpView.vue';

export interface ShellMountOptions {
  readonly runtime: CompositionRuntime;
  readonly windowId: string;
  readonly bridge: UiBridge;
  readonly navigation: ShellNavigation;
  readonly routeHost?: UiRouteHost;
}

export function createSlotHost(options: ShellMountOptions): UiSlotHost {
  const mounts = new WeakMap<object, Map<string, {generation: number; content: string; context: ShallowRef<JsonObject>; node: VNode; scope: UiMountScope}>>();
  const renderSlot = (frame: UiMountFrame, slotId: string, def: SlotDefinition, context: JsonObject, nextAncestors: ReadonlySet<string>, instance: object = frame): VNodeChild[] => {
    const snapshot = options.runtime.snapshot;
    if (!snapshot) {
      throw new UiSdkError('no_composition', 'slot rendered before first composition');
    }
    const candidates = resolveSlotCandidates(snapshot, frame.owner, slotId, def.contract, def.context_contract, def.multiplicity);
    if (candidates.status === 'conflict') {
      throw new UiSdkError('placement_conflict', `slot ${slotId} has several placements and no selection`);
    }
    if (def.required && candidates.entries.length === 0) {
      throw new UiSdkError('empty_required_slot', `required slot ${slotId} has no placement`);
    }
    let cached = mounts.get(instance);
    if (!cached) {cached = new Map(); mounts.set(instance, cached);}
    const retained = new Set<string>();
    const nodes = candidates.entries.flatMap(entry => {
      const key = `${slotId}:${ownerKey(entry.owner)}:${entry.localId}`;
      retained.add(key);
      let node: VNodeChild;
      if (entry.payload.content.type === 'component') {
        const signature = JSON.stringify(entry.payload.content);
        let current = cached!.get(key);
        if (!current || current.generation !== snapshot.generation || current.content !== signature || current.scope.disposed) {
          const value = shallowRef(context);
          const mounted = mountComponent(options, entry.owner, entry.payload.content, context, nextAncestors, entry.localId, frame, def.context_contract, null, value);
          current = {generation: snapshot.generation, content: signature, context: value, node: mounted, scope: mounted.props!.scope as UiMountScope};
          cached!.set(key, current);
        } else current.context.value = context;
        node = current.node;
      } else node = renderContent(options, entry.owner, entry.payload.content, context, nextAncestors, entry.localId, frame, def.context_contract, null);
      return entry.payload.help_ref ? [node, h(HelpView, {docId: helpDocId(options, entry.owner, entry.payload.help_ref), helpRef: entry.payload.help_ref, env: options, ctx: bridgeContext(options, entry.owner, frame.surface_ref, entry.localId, def.context_contract)})] : [node];
    });
    for (const key of cached.keys()) if (!retained.has(key)) cached.delete(key);
    return nodes;
  };
  return {renderSlot};
}


function helpDocId(options: ShellMountOptions, owner: OwnerRef, helpRef: UiHelpRef): string {
  const payload = options.runtime.snapshot?.documents.get(`${owner.instance_id}/${helpRef.local_id}`) ?? null;
  const docId = payload?.['doc_id'];
  return typeof docId === 'string' && docId !== '' ? docId : helpRef.local_id;
}

export function mountSurfaceContent(options: ShellMountOptions, surface: SurfaceEntry, context: JsonObject, ancestors: ReadonlySet<string> = new Set()): VNodeChild {
  const node = renderContent(options, surface.owner, surface.payload.content, context, ancestors, null, null, surface.payload.context_contract, surface.localId);
  if (!surface.payload.help_ref) {
    return node;
  }
  const mountKey = isVNode(node) && typeof node.props?.mountKey === 'string'
    ? node.props.mountKey
    : `${options.runtime.snapshot?.generation}:${ownerKey(surface.owner)}:${surface.localId}`;
  return h(Fragment, {key: mountKey, mountKey}, [
    node,
    h(HelpView, {docId: helpDocId(options, surface.owner, surface.payload.help_ref), helpRef: surface.payload.help_ref, env: options, ctx: bridgeContext(options, surface.owner, {owner: surface.owner, kind: 'surface', local_id: surface.localId}, null, surface.payload.context_contract)}),
  ]);
}

function renderContent(
  options: ShellMountOptions,
  owner: OwnerRef,
  content: UiContent,
  context: JsonObject,
  ancestors: ReadonlySet<string>,
  placementLocalId: string | null,
  parentFrame: UiMountFrame | null,
  contextContract: string,
  surfaceLocalId: string | null,
): VNodeChild {
  if (content.type === 'component') {
    return mountComponent(options, owner, content, context, ancestors, placementLocalId, parentFrame, contextContract, surfaceLocalId);
  }
  return mountDeclarative(options, owner, content, context, placementLocalId, parentFrame, contextContract, surfaceLocalId);
}

function mountDeclarative(
  options: ShellMountEnv,
  owner: OwnerRef,
  content: Exclude<UiContent, {type: 'component'}>,
  context: JsonObject,
  placementLocalId: string | null,
  parentFrame: UiMountFrame | null,
  contextContract: string,
  surfaceLocalId: string | null,
): VNode {
  const snapshot = options.runtime.snapshot;
  if (!snapshot) {
    throw new UiSdkError('no_composition', 'render before first composition');
  }
  if (!parentFrame && !surfaceLocalId) throw new UiSdkError('bad_surface', 'root surface requires a local ID');
  const surfaceRef: UiRef = parentFrame ? parentFrame.surface_ref : {owner, kind: 'surface', local_id: surfaceLocalId!};
  const ctx = bridgeContext(options, owner, surfaceRef, placementLocalId, contextContract);
  if (content.type === 'view_ref') {
    if (owner.source !== 'backend') {
      return h(Unavailable, {reason: 'client declarations cannot reference backend views'});
    }
    const payload = snapshot.views.get(`${owner.instance_id}/${content.view_ref.local_id}`);
    if (!payload || payload['renderer'] !== 'form.v0') {
      return h(Unavailable, {reason: 'view is missing or has no form.v0 renderer'});
    }
    return h(FormView, {
      key: JSON.stringify([ctx.scope_key, ownerKey(owner), content.view_ref.local_id]),
      payload: payload as unknown as FormViewPayload,
      env: options,
      ctx,
    });
  }
  if (content.type === 'action') {

    return h(Action, {title: content.title, activate: content.activate, env: options, ctx, sources: {context, form: context}});
  }
  return h(ListView, {content, env: options, ctx, context});
}

export function mountComponent(
  options: ShellMountOptions,
  owner: OwnerRef,
  content: Extract<UiContent, {type: 'component'}>,
  context: JsonObject,
  ancestors: ReadonlySet<string>,
  placementLocalId: string | null,
  parentFrame: UiMountFrame | null,
  contextContract: string,
  surfaceLocalId: string | null,
  contextSource?: ShallowRef<JsonObject>,
): VNode {
  const runtime = options.runtime;
  const snapshot = runtime.snapshot;
  if (!snapshot) {
    throw new UiSdkError('no_composition', 'mount before first composition');
  }
  const module: UiModuleDefinition | undefined = snapshot.registry.modules.get(content.module_id);
  const component = module?.components[content.export_id];
  if (!module || !component) {

    if (content.fallback) {
      return mountDeclarative(options, owner, content.fallback, context, placementLocalId, parentFrame, contextContract, surfaceLocalId);
    }
    return h(Unavailable, {reason: `module ${content.module_id}/${content.export_id} is missing`});
  }
  const instanceEntry = runtime.instances.get(ownerKey(owner));
  if (!instanceEntry) {
    throw new UiSdkError('no_instance', `no instance for ${ownerKey(owner)}`);
  }
  if (!parentFrame && !surfaceLocalId) throw new UiSdkError('bad_surface', 'root surface requires a local ID');
  const scope = createMountScope();
  const mountKey = registerMount(runtime, owner, scope);
  const surfaceRef = parentFrame ? parentFrame.surface_ref : {owner, kind: 'surface' as const, local_id: surfaceLocalId!};
  const captured: UiCapturedMount = {
    owner,
    window_id: options.windowId,
    surface_ref: surfaceRef,
    scope_key: `${options.windowId}:${snapshot.generation}:${surfaceRef.local_id}:${placementLocalId ?? '-'}`,
    placement_ref: placementLocalId ? {owner, kind: 'placement', local_id: placementLocalId} : null,
    context_contract: content.props_contract,
    generation: snapshot.generation,
  };
  const ctx = createUiPluginContext({
    catalog: snapshot.catalog,
    bridge: options.bridge,
    mount: captured,
    scope,
    design: runtime.design,
    state: instanceEntry.instance.state,
    catalogToken: runtime.bridgeOptions.catalogToken,
    hostEpoch: snapshot.hostEpoch,
    catalogRevision: snapshot.catalogRevision,
    navigation: {openSurface: async (ref, value) => { await options.navigation.openSurfaceFor(owner, ref, value); },
      ...(options.navigation.snapshot ? {snapshot: options.navigation.snapshot} : {}),
      ...(options.navigation.subscribe ? {subscribe: options.navigation.subscribe} : {}),
      ...(options.navigation.openEntry ? {openEntry: options.navigation.openEntry} : {}),
      ...(options.navigation.pin ? {pin: options.navigation.pin} : {}),
    },
  });
  const frame: UiMountFrame = {
    owner,
    module_id: content.module_id,
    export_id: content.export_id,
    slots: module.slots,
    surface_ref: surfaceRef,
    ancestors: parentFrame ? parentFrame.ancestors : ancestors,
  };
  return h(MountHost, {key: mountKey, frame, ctx, scope, mountKey, runtime, routeHost: options.routeHost}, {default: () => h(component.component, {context: contextSource?.value ?? context})});
}

const MountHost = defineComponent({
  name: 'UiMountHost',
  props: {
    frame: {type: Object as PropType<UiMountFrame>, required: true},
    ctx: {type: Object as PropType<unknown>, required: true},
    scope: {type: Object as PropType<UiMountScope>, required: true},
    mountKey: {type: String, required: true},
    runtime: {type: Object as PropType<CompositionRuntime>, required: true},
    routeHost: {type: Object as PropType<UiRouteHost>, required: false, default: undefined},
  },
  setup(props, {slots}) {
    provide(UI_MOUNT_FRAME_KEY, props.frame);
    provide(UI_CONTEXT_KEY, props.ctx as never);
    provide(UI_SLOT_HOST_KEY, hostOf(props.runtime));
    if (props.routeHost) provide(UI_ROUTE_HOST_KEY, props.routeHost);
    onUnmounted(() => {
      const internals = scopeInternalsOf(props.scope);
      internals.abort();
      const callbacks = internals.callbacks.slice();
      internals.callbacks.length = 0;
      releaseMount(props.runtime, props.mountKey, props.scope);
      void Promise.all(callbacks.map(callback => Promise.resolve().then(callback).catch(() => {})));
    });
    return () => slots.default?.();
  },
});

const runtimeHosts = new WeakMap<CompositionRuntime, UiSlotHost>();

function hostOf(runtime: CompositionRuntime): UiSlotHost {
  const host = runtimeHosts.get(runtime);
  if (!host) {
    throw new UiSdkError('no_slot_host', 'runtime has no bound slot host');
  }
  return host;
}

export function bindSlotHost(options: ShellMountOptions, host: UiSlotHost): void {
  runtimeHosts.set(options.runtime, host);
}

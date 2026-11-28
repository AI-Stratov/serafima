import {shallowRef, type Ref, type ShallowRef, type VNodeChild} from 'vue';
import type {JsonObject, OwnerRef, UiBridge, UiCatalog, UiDesign, UiNavigationEntry, UiPreferenceKey} from '@serafima/ui-sdk';
import {ownerKey, parseUiCatalog, UiSdkError} from '@serafima/ui-sdk';
import {applyComposition, createCompositionRuntime, disposeComposition, type CompositionRuntime, type SurfaceEntry} from './composition';
import {defaultBridge} from './bridge';
import {productDesign} from './design';
import {createNavigation, type ShellRoute} from './navigation';
import {bindSlotHost, createSlotHost, mountSurfaceContent, type ShellMountOptions} from './mount';
import {buildRegistry, ownerMatchesSelector, parseClientProfile, requiresBackendCatalog, type ClientProfile, type UiSelectorOwnerRef} from './registry';
import type {ShellNavigation} from './navigation';
import * as generatedRegistry from './registry.generated';
import {checkNativeCompatibility, type NativeRequirement} from './nativeCompatibility';
import {nativeCapabilities, productInfo} from './product';
import profileRaw from './product-profile.json';
import {bridgeContext} from './render';
import {NavigationState} from './navigationState';

export interface ShellNavigationEntry {
  readonly owner: OwnerRef;
  readonly localId: string;
  readonly title: string;
  readonly kind?: UiNavigationEntry['kind'];
}

export interface ShellBoot {
  readonly rootRendered: ShallowRef<VNodeChild | null>;
  readonly navigationEntries: Ref<readonly ShellNavigationEntry[]>;
  readonly backendUnavailable: Ref<boolean>;
  readonly refreshing: Ref<boolean>;
  readonly route: Ref<ShellRoute | null>;
  readonly rendered: ShallowRef<VNodeChild | null>;
  readonly bootError: Ref<string | null>;
  readonly windowId: string;
  readonly navigation: ShellNavigation;
  readonly frameActive: Ref<boolean>;
  refresh(): Promise<void>;
  dispose(): Promise<void>;
}

export interface ShellBootOptions {
  readonly windowId?: string;
  readonly bridge?: UiBridge;
  readonly profile?: ClientProfile;
  readonly design?: UiDesign;
}

function localProfile(profile: ClientProfile, windowId: string): ClientProfile | null {
  if (profile.windows.find(window => window.window_id === windowId)?.root_surface.owner.source !== 'client') return null;
  return {
    ...profile,
    client_instances: profile.client_instances.map(instance => ({...instance, bindings: {}})),
    windows: profile.windows.filter(window => window.root_surface.owner.source === 'client'),
    roles: profile.roles.map(role => ({...role, providers: role.providers.filter(provider => provider.source === 'client')})),
    selections: profile.selections.filter(selection => selection.slot.owner.source === 'client' && selection.placement.owner.source === 'client'),
  };
}

function ownerSelector(owner: {source: 'client' | 'backend'; instance_id: string}): UiSelectorOwnerRef {
  return owner.source === 'client' ? {source: 'client', instance_id: owner.instance_id} : {source: 'backend', endpoint: 'primary', instance_id: owner.instance_id};
}

export function bootShell(options: ShellBootOptions = {}): ShellBoot {
  const windowId = options.windowId ?? 'main';
  const route = shallowRef<ShellRoute | null>(null);
  const rendered = shallowRef<VNodeChild | null>(null);
  const rootRendered = shallowRef<VNodeChild | null>(null);
  const navigationEntries = shallowRef<readonly ShellNavigationEntry[]>([]);
  const backendUnavailable = shallowRef(false);
  const refreshing = shallowRef(false);
  const bootError = shallowRef<string | null>(null);
  const frameActive = shallowRef(false);
  const navigationState = new NavigationState();
  const profile = options.profile ?? parseClientProfile(profileRaw);
  const registry = buildRegistry(generatedRegistry.GENERATED_MODULES, profile);
  const runtime = createCompositionRuntime({catalogToken: null, design: options.design ?? productDesign()});
  const bridge = options.bridge ?? defaultBridge();
  const surfaceOf = (selector: UiSelectorOwnerRef, localId: string): SurfaceEntry | null => {
    const snapshot = runtime.snapshot;
    if (!snapshot) {
      return null;
    }
    for (const entry of snapshot.surfaces.values()) {
      if (entry.localId === localId && ownerMatchesSelector(entry.owner, selector)) {
        return entry;
      }
    }
    return null;
  };
  const root = profile.windows.find(window => window.window_id === windowId)?.root_surface;
  const isRoot = (owner: OwnerRef, localId: string): boolean => root !== undefined && root.local_id === localId && ownerMatchesSelector(owner, root.owner);
  let navigation: ShellNavigation;
  const keyOf = (entry: {owner: OwnerRef; localId: string}): string => `${ownerKey(entry.owner)}/${entry.localId}`;
  const optionsOf = (): ShellMountOptions => ({runtime, windowId, bridge, navigation, routeHost: {
    renderRoute: frame => {
      const content = root ? surfaceOf(root.owner, root.local_id)?.payload.content : null;
      if (!frameActive.value || !root || frame.surface_ref.kind !== 'surface' || !isRoot(frame.owner, frame.surface_ref.local_id) || content?.type !== 'component' || frame.module_id !== content.module_id || frame.export_id !== content.export_id) throw new UiSdkError('route_outlet_forbidden', 'route outlet is only available to the primary frame');
      return route.value ? rendered.value : null;
    },
  }});

  navigation = createNavigation(runtime, windowId, bridge, next => {
    if (isRoot(next.owner, next.localId)) {
      route.value = null;
      rendered.value = rootRendered.value;
      const entry = surfaceOf(root!.owner, root!.local_id);
      if (entry) navigationState.select(keyOf(entry));
      return;
    }
    route.value = next;
    const entry = surfaceOf(ownerSelector(next.owner), next.localId);
    rendered.value = entry ? mountSurfaceContent(optionsOf(), entry, next.context as Parameters<typeof mountSurfaceContent>[2]) : null;
    if (entry) navigationState.select(keyOf(entry));
  });
  navigation.snapshot = navigationState.snapshot;
  navigation.subscribe = navigationState.subscribe;
  navigation.pin = navigationState.pin;
  navigation.openEntry = async key => {
    navigationState.require(key);
    const entry = navigationEntries.value.find(value => keyOf(value) === key);
    if (!entry) throw new UiSdkError('unknown_surface', 'Раздел больше недоступен.');
    await navigation.openSurfaceFor(entry.owner, {kind: 'surface', local_id: entry.localId}, {});
  };
  const mountOptions = optionsOf();
  bindSlotHost(mountOptions, createSlotHost(mountOptions));
  let running: Promise<void> = Promise.resolve();
  let disposed = false;

  const apply = async (): Promise<void> => {
    const previousRoute = route.value;
    if (profile.roles.some(role => role.role === 'frame')) {
      const capabilities = await nativeCapabilities();
      const required = ['ui.command.operation-key.v1', 'text.submit.operation-key.v1', 'text.submit.model-ref.v1', 'ui.preferences.v1'];
      if (required.some(feature => !capabilities.features.includes(feature))) throw new UiSdkError('native_cohort_required', 'Для нового рабочего места установите совместимый комплект приложения.');
    }
    const requirements = (generatedRegistry as {GENERATED_NATIVE_REQUIREMENTS?: readonly NativeRequirement[]}).GENERATED_NATIVE_REQUIREMENTS ?? [];
    if (requirements.length > 0) {
      let native: unknown;
      try {native = await productInfo();}
      catch {throw new UiSdkError('native_cohort_required', 'Не удалось проверить совместимость приложения. Установите полный пакет интерфейса и Native.');}
      checkNativeCompatibility(requirements, native);
    }
    let catalog: UiCatalog | null = null;
    let activeProfile = profile;
    backendUnavailable.value = false;
    if (requiresBackendCatalog(profile)) {
      let raw: UiCatalog | null = null;
      try {
        raw = await bridge.catalogGet();
      } catch (reason) {
        const fallback = localProfile(profile, windowId);
        if (!fallback) throw reason;
        activeProfile = fallback;
        backendUnavailable.value = true;
      }
      if (!backendUnavailable.value) catalog = parseUiCatalog(raw);
    }
    if (disposed) return;
    const snapshot = await applyComposition(runtime, registry, activeProfile, catalog);
    if (disposed) return;
    bootError.value = null;
    route.value = null;
    if (!root) return;
    const entry = surfaceOf(root.owner, root.local_id);
    if (!entry) throw new UiSdkError('unknown_surface', `root surface ${root.local_id} is not declared for window ${windowId}`);
    const frame = profile.roles.find(role => role.role === 'frame');
    if (frame && (frame.providers.length !== 1 || !ownerMatchesSelector(entry.owner, frame.providers[0]!) || frame.surfaces && (frame.surfaces.length !== 1 || frame.surfaces[0] !== entry.localId))) throw new UiSdkError('bad_navigation', 'frame must select the declared primary root');
    frameActive.value = frame !== undefined;
    const providers = snapshot.roleOwners.get('navigation') ?? [];
    const settings = profile.roles.find(role => role.role === 'settings');
    const settingEntries = settings ? [...snapshot.surfaces.values()].filter(surface => surface.payload.presentation === 'route' && settings.providers.some(owner => ownerMatchesSelector(surface.owner, owner)) && (!settings.surfaces || settings.surfaces.includes(surface.localId))) : [];
    if (settings?.surfaces && settings.surfaces.some(id => settingEntries.filter(surface => surface.localId === id).length !== 1)) throw new UiSdkError('bad_navigation', 'settings selector is missing or ambiguous');
    const entries: ShellNavigationEntry[] = providers.length === 0 && !frameActive.value ? [] : [{owner: entry.owner, localId: entry.localId, title: entry.payload.title, kind: 'root'}];
    for (const surface of snapshot.surfaces.values()) {
      if (surface.payload.presentation === 'route' && !isRoot(surface.owner, surface.localId) && providers.some(owner => ownerMatchesSelector(surface.owner, ownerSelector(owner)))) {
        entries.push({owner: surface.owner, localId: surface.localId, title: surface.payload.title, kind: settingEntries.includes(surface) ? 'settings' : 'plugin'});
      }
    }
    navigationEntries.value = entries;
    navigationState.setEntries(entries.map(value => ({key: keyOf(value), title: value.title, kind: value.kind ?? 'plugin'})));
    navigationState.select(keyOf(entry));
    if (frameActive.value) {
      const surface = {owner: entry.owner, kind: 'surface' as const, local_id: entry.localId};
      const key: UiPreferenceKey = {owner: entry.owner, surface, namespace: 'shell.navigation.v1'};
      const ctx = bridgeContext(optionsOf(), entry.owner, surface, null, entry.payload.context_contract);
      try {
        if (!bridge.preferenceRead || !bridge.preferenceSave) throw new UiSdkError('preferences_unavailable', 'Для закреплений обновите приложение.');
        await navigationState.load(() => bridge.preferenceRead!(ctx, key), value => bridge.preferenceSave!(ctx, key, value));
      } catch {}
    }
    rootRendered.value = mountSurfaceContent(optionsOf(), entry, {} as JsonObject);
    rendered.value = rootRendered.value;
    if (previousRoute && entries.some(value => ownerKey(value.owner) === ownerKey(previousRoute.owner) && value.localId === previousRoute.localId)) {
      await navigation.openSurfaceFor(previousRoute.owner, {kind: 'surface', local_id: previousRoute.localId}, previousRoute.context);
    }
  };

  const run = (): Promise<void> => {
    if (disposed || refreshing.value) {
      return running;
    }
    refreshing.value = true;
    running = apply().catch(reason => {
      rendered.value = null;
      rootRendered.value = null;
      bootError.value = reason instanceof Error ? reason.message : String(reason);
    }).finally(() => { refreshing.value = false; });
    return running;
  };
  void run();

  return {
    rootRendered,
    navigationEntries,
    backendUnavailable,
    refreshing,
    windowId,
    navigation,
    frameActive,
    route,
    rendered,
    bootError,
    refresh: () => run(),
    dispose: async () => {
      disposed = true;
      rendered.value = null;
      rootRendered.value = null;
      route.value = null;
      await running;
      await disposeComposition(runtime);
      runtime.instances.clear();
    },
  };
}

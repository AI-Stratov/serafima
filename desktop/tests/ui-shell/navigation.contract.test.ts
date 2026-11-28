import {describe, expect, it} from 'vitest';
import {EMPTY, makeCatalog, makeModule, makeRegistry, makeRuntime, backendSurface, defaultProfile} from './fixtures';
import {applyComposition} from '../../front/src/shell/composition';
import {createNavigation} from '../../front/src/shell/navigation';
import {UiSdkError} from '@serafima/ui-sdk';

const surfacePayload = (content: unknown, presentation: string, contract = EMPTY) => ({title: 'T', presentation, context_contract: contract, content, help_ref: null});
const componentContent = (moduleId: string) => ({type: 'component', module_id: moduleId, export_id: 'main', props_contract: EMPTY, fallback: null});

async function bootedNavigation(options: {presentations?: Record<string, string>} = {}) {
  const declarations = [
    backendSurface('main', surfacePayload(componentContent('m1'), options.presentations?.main ?? 'route')),
    backendSurface('settings', surfacePayload(componentContent('m1'), options.presentations?.settings ?? 'route')),
    backendSurface('prefs', surfacePayload(componentContent('m1'), options.presentations?.prefs ?? 'window')),
  ];
  const catalog = makeCatalog({instanceIds: ['backend-main'], declarations});
  const registry = makeRegistry([makeModule({moduleId: 'm1'})]);
  const runtime = makeRuntime();
  await applyComposition(runtime, registry, defaultProfile(), catalog);
  const windows: Array<{surface: unknown; context: unknown}> = [];
  const navigation = createNavigation(runtime, 'main', {openSurface: async (_ctx: unknown, request: {surface: unknown; context: unknown}) => {
    windows.push({surface: request.surface, context: request.context});
  }} as never, () => {});
  return {navigation, runtime, windows};
}

describe('shell navigation', () => {
  it('opens a declared surface as a route', async () => {
    const {navigation} = await bootedNavigation();
    const routes: Array<{localId: string}> = [];
    const nav = createNavigation((await bootedNavigation()).runtime, 'main', {openSurface: async () => {}} as never, route => {
      routes.push({localId: route.localId});
    });
    const presentation = await nav.openSurfaceFor({source: 'backend', server_id: 'primary', instance_id: 'backend-main'}, {kind: 'surface', local_id: 'settings'}, {});
    expect(presentation).toBe('route');
    expect(routes.map(route => route.localId)).toEqual(['settings']);
    void navigation;
  });

  it('opens a window presentation through the bridge', async () => {
    const {navigation, windows} = await bootedNavigation();
    const presentation = await navigation.openSurfaceFor({source: 'backend', server_id: 'primary', instance_id: 'backend-main'}, {kind: 'surface', local_id: 'prefs'}, {});
    expect(presentation).toBe('window');
    expect(windows).toHaveLength(1);
    expect((windows[0]?.surface as {local_id: string}).local_id).toBe('prefs');
  });

  it('rejects an undeclared surface', async () => {
    const {navigation} = await bootedNavigation();
    await expect(navigation.openSurfaceFor({source: 'backend', server_id: 'primary', instance_id: 'backend-main'}, {kind: 'surface', local_id: 'ghost'}, {})).rejects.toMatchObject({code: 'unknown_surface'});
  });

  it('rejects a non-empty context against ui.empty.v1', async () => {
    const {navigation} = await bootedNavigation();
    await expect(navigation.openSurfaceFor({source: 'backend', server_id: 'primary', instance_id: 'backend-main'}, {kind: 'surface', local_id: 'settings'}, {x: 1})).rejects.toMatchObject({code: 'bad_context'});
  });

  it('rejects navigation before any composition', async () => {
    const runtime = makeRuntime();
    const navigation = createNavigation(runtime, 'main', {openSurface: async () => {}} as never, () => {});
    await expect(navigation.openSurfaceFor({source: 'client', instance_id: 'c'}, {kind: 'surface', local_id: 'x'}, {})).rejects.toMatchObject({code: 'no_composition'});
  });

  it('keeps UiSdkError as the rejection type', async () => {
    const {navigation} = await bootedNavigation();
    try {
      await navigation.openSurfaceFor({source: 'backend', server_id: 'primary', instance_id: 'backend-main'}, {kind: 'surface', local_id: 'ghost'}, {});
      expect.unreachable();
    } catch (error) {
      expect(error).toBeInstanceOf(UiSdkError);
    }
  });
});

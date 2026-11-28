import {readFileSync} from 'node:fs';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {bootShell} from '../../front/src/shell/boot';
import {nativeCapabilities} from '../../front/src/shell/product';
import {defaultProfile} from './fixtures';

const state = vi.hoisted(() => ({created: vi.fn()}));
vi.mock('../../front/src/shell/registry.generated', async () => {
  const {makeModule, EMPTY} = await import('./fixtures');
  return {GENERATED_MODULES: [makeModule({moduleId: 'capability-frame', onInstance: state.created, declarations: [{kind: 'ui.surface', local_id: 'main', payload: {title: 'Frame', presentation: 'route', context_contract: EMPTY, help_ref: null, content: {type: 'component', module_id: 'capability-frame', export_id: 'main', props_contract: EMPTY}}}]})], GENERATED_NATIVE_REQUIREMENTS: []};
});

function ownerResponse(): {version: string; features: string[]} {
  const source = readFileSync(new URL('../../src/ui/commands.rs', import.meta.url), 'utf8');
  const cargo = readFileSync(new URL('../../Cargo.toml', import.meta.url), 'utf8');
  const version = cargo.match(/^version = "([^"]+)"/m)?.[1];
  const body = source.match(/pub fn ui_native_capabilities\(\) -> Value \{\s*serde_json::json!\((\{[\s\S]*?\})\)\s*\}/)?.[1];
  if (!version || !body) throw new Error('Native capability owner fixture is unavailable');
  return JSON.parse(body.replace('env!("CARGO_PKG_VERSION")', JSON.stringify(version))) as {version: string; features: string[]};
}

function runtime(response: unknown) {
  const invoke = vi.fn(async (command: string) => {
    if (command !== 'ui_native_capabilities') throw new Error('Unexpected Native command');
    return response;
  });
  vi.stubGlobal('window', {__TAURI__: {core: {invoke}}});
  return invoke;
}

afterEach(() => {vi.unstubAllGlobals(); state.created.mockClear();});

describe('Native capability owner contract', () => {
  it('accepts the actual Rust owner response before mounting the frame', async () => {
    const response = ownerResponse();
    const invoke = runtime(response);
    await expect(nativeCapabilities()).resolves.toEqual(response);
    expect(invoke).toHaveBeenCalledExactlyOnceWith('ui_native_capabilities', {});
  });

  it.each(['0.1.4', '0.1.5', '0.2.0'])('accepts Native version %s with declared future feature names', async version => {
    const response = {...ownerResponse(), version};
    response.features.push('native.future-feature.v2');
    runtime(response);
    await expect(nativeCapabilities()).resolves.toEqual(response);
  });

  it.each([null, undefined, [], {}, {version: 1, features: []}, {version: 2, features: []}, {version: '1', features: []}, {version: '0.1', features: []}, {version: '0.1.4-preview', features: []}, {version: '0.1.4', features: null}, {version: '0.1.4', features: {}}, {version: '0.1.4', features: [1]}, {version: '0.1.4', features: ['ui.preferences.v1', null]}])('refuses malformed or foreign Native response %#', async response => {
    runtime(response);
    await expect(nativeCapabilities()).rejects.toMatchObject({code: 'native_cohort_required', message: 'Не удалось проверить возможности приложения.'});
  });

  it('retains the explicit feature gate before creating a module or using a bridge', async () => {
    const response = ownerResponse();
    response.features = response.features.filter(value => value !== 'text.submit.model-ref.v1');
    runtime(response);
    const bridgeCall = vi.fn();
    const boot = bootShell({profile: defaultProfile({client_instances: [{instance_id: 'frame', module_id: 'capability-frame', config: {}, bindings: {}}], windows: [{window_id: 'main', root_surface: {owner: {source: 'client', instance_id: 'frame'}, kind: 'surface', local_id: 'main'}}], roles: [{role: 'frame', providers: [{source: 'client', instance_id: 'frame'}], surfaces: ['main']}]}), bridge: new Proxy({}, {get: () => bridgeCall}) as never});
    await boot.refresh();
    expect(boot.bootError.value).toBe('Для нового рабочего места установите совместимый комплект приложения.');
    expect(state.created).not.toHaveBeenCalled();
    expect(bridgeCall).not.toHaveBeenCalled();
    expect(boot.rootRendered.value).toBeNull();
    await boot.dispose();
  });
});

import {describe, expect, it} from 'vitest';
import {EMPTY, makeModule, makeRegistry, defaultProfile, makeCatalog} from './fixtures';
import {buildRegistry, ownerMatchesSelector, parseClientProfile, RegistryError} from '../../front/src/shell/registry';
import {resolveRoleOwners} from '../../front/src/shell/roles';
import {EMPTY_CONTEXT_CONTRACT, type UiModuleDefinition} from '@serafima/ui-sdk';

describe('registry', () => {
  it('accepts a valid pair of modules', () => {
    const registry = makeRegistry([
      makeModule({moduleId: 'a', contexts: {'chat.v1': (value: unknown) => value as never}}),
      makeModule({moduleId: 'b', contextRequires: {'chat.v1': 'a'}}),
    ]);
    expect(registry.modules.size).toBe(2);
  });

  const expectCode = (run: () => unknown, code: string) => {
    try {
      run();
      expect.unreachable();
    } catch (error) {
      expect((error as {code?: string}).code).toBe(code);
    }
  };

  it('rejects unsupported UI API artifacts that do not call the SDK helper', () => {
    const foreign = {...makeModule({moduleId: 'foreign'}), ui_api: '99'} as unknown as UiModuleDefinition;
    expectCode(() => buildRegistry([foreign], defaultProfile()), 'unsupported_ui_api');
  });

  it('rejects duplicate module ids', () => {
    expectCode(() => buildRegistry([makeModule({moduleId: 'a'}), makeModule({moduleId: 'a'})], defaultProfile()), 'duplicate_module');
  });

  it('rejects component slot references outside module slots', () => {
    expectCode(() => makeRegistry([makeModule({moduleId: 'a', components: {main: {props_contract: EMPTY, slot_ids: ['body']}}})]), 'unlisted_slot');
  });

  it('rejects missing context provider module', () => {
    expectCode(() => makeRegistry([makeModule({moduleId: 'a', contextRequires: {'chat.v1': 'ghost'}})]), 'missing_provider');
  });

  it('rejects context provider contract mismatch', () => {
    const provider = makeModule({moduleId: 'p', contexts: {'other.v1': (value: unknown) => value as never}});
    const consumer = makeModule({moduleId: 'c', contextRequires: {'chat.v1': 'p'}});
    expectCode(() => makeRegistry([provider, consumer]), 'provider_mismatch');
  });

  it('rejects context require cycles', () => {
    const withContexts = [
      makeModule({moduleId: 'a', contexts: {'x.v1': (value: unknown) => value as never}, contextRequires: {'y.v1': 'b'}}),
      makeModule({moduleId: 'b', contexts: {'y.v1': (value: unknown) => value as never}, contextRequires: {'x.v1': 'a'}}),
    ];
    expectCode(() => makeRegistry(withContexts), 'module_cycle');
  });

  it('rejects duplicate client declarations of the same kind and local id', () => {
    const module = makeModule({
      moduleId: 'a',
      declarations: [
        {kind: 'ui.query', local_id: 'q', payload: {service: {contract: 'x.v1'}, input_schema: {}}},
        {kind: 'ui.query', local_id: 'q', payload: {service: {contract: 'x.v1'}, input_schema: {}}},
      ],
    });
    expectCode(() => makeRegistry([module]), 'bad_declaration');
  });

  it('keeps EMPTY_CONTEXT_CONTRACT owned by the sdk', () => {
    expect(EMPTY_CONTEXT_CONTRACT).toBe('ui.empty.v1');
    expect(EMPTY).toBe('ui.empty.v1');
  });

  it('rejects an unknown profile instance module', () => {
    const profile = defaultProfile({client_instances: [{instance_id: 'i1', module_id: 'ghost', config: {}, bindings: {}}]});
    expectCode(() => buildRegistry([makeModule({moduleId: 'a'})], profile), 'unknown_module');
  });

  it('provides makeCatalog for composition tests', () => {
    const catalog = makeCatalog({instanceIds: ['backend-main'], declarations: []});
    expect(catalog.server_id).toBe('primary');
  });

  it('parses backend bindings per alias with exact binding fields', () => {
    const profile = defaultProfile({client_instances: [{instance_id: 'c1', module_id: 'a', config: {}, bindings: {primary: {endpoint: 'primary', instance_id: 'backend-main'}}}]});
    expect(profile.client_instances[0]?.bindings['primary']).toEqual({endpoint: 'primary', instance_id: 'backend-main'});
    expect(() => parseClientProfile({version: 1, client_instances: [{instance_id: 'c1', module_id: 'a', config: {}, bindings: {primary: {endpoint: 'primary', instance_id: 'backend-main', extra: 1}}}], windows: [], roles: [], selections: []})).toThrow();
  });

  it('backend owner selector requires the exact instance_id', () => {
    const profile = defaultProfile({roles: [{role: 'body', providers: [{source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}]}]});
    expect(profile.roles[0]?.providers[0]).toEqual({source: 'backend', endpoint: 'primary', instance_id: 'backend-main'});
    expect(() => parseClientProfile({version: 1, client_instances: [], windows: [], roles: [{role: 'body', providers: [{source: 'backend', endpoint: 'primary'}]}], selections: []})).toThrow();
  });

  it('matches backend owners only by exact instance_id', () => {
    const owner = (instanceId: string) => ({source: 'backend', server_id: 'srv', instance_id: instanceId} as const);
    expect(ownerMatchesSelector(owner('i1'), {source: 'backend', endpoint: 'primary', instance_id: 'i1'})).toBe(true);
    expect(ownerMatchesSelector(owner('i1'), {source: 'backend', endpoint: 'primary', instance_id: 'i2'})).toBe(false);
  });

  it('resolves role backend providers to their exact catalog instance', () => {
    const profile = defaultProfile({roles: [{role: 'body', providers: [{source: 'backend', endpoint: 'primary', instance_id: 'backend-main'}]}]});
    const owners = resolveRoleOwners(profile, makeCatalog({instanceIds: ['backend-main', 'backend-other']}));
    expect(owners.get('body')).toEqual([{source: 'backend', server_id: 'primary', instance_id: 'backend-main'}]);
  });
});

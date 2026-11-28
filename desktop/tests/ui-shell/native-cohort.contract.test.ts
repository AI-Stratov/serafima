import {expect, it, vi} from 'vitest';
import {bootShell} from '../../front/src/shell/boot';
import {defaultProfile} from './fixtures';
import {checkNativeCompatibility} from '../../front/src/shell/nativeCompatibility';

const state = vi.hoisted(() => ({created: vi.fn(), productInfo: vi.fn()}));
vi.mock('../../front/src/shell/product', () => ({productInfo: state.productInfo}));
vi.mock('../../front/src/shell/registry.generated', async () => {
  const {makeModule, EMPTY} = await import('./fixtures');
  return {GENERATED_MODULES: [makeModule({moduleId: 'cohort', onInstance: state.created, declarations: [{kind:'ui.surface', local_id:'main', payload:{title:'Drafts', presentation:'route', context_contract:EMPTY, help_ref:null, content:{type:'component',module_id:'cohort',export_id:'main',props_contract:EMPTY}}}]})], GENERATED_NATIVE_REQUIREMENTS:[{package:'cohort', native_min_version:'0.1.1', remote_manifest_schema:'serafima.remote-product/2'}]};
});

it.each(['old','missing','unavailable'])('rejects %s Native identity before a module instance or any bridge operation exists', async kind => {
  state.created.mockClear();
  if (kind === 'unavailable') state.productInfo.mockRejectedValue(new Error('unknown Native command'));
  else state.productInfo.mockResolvedValue(kind === 'old' ? {product_version:'0.1.0'} : {});
  const calls = vi.fn();
  const boot = bootShell({profile:defaultProfile({client_instances:[{instance_id:'cohort',module_id:'cohort',config:{},bindings:{}}],windows:[{window_id:'main',root_surface:{owner:{source:'client',instance_id:'cohort'},kind:'surface',local_id:'main'}}],roles:[]}),bridge:new Proxy({}, {get:()=>calls}) as never});
  await boot.refresh();
  expect(boot.bootError.value).toContain(kind === 'unavailable' ? 'Не удалось проверить совместимость' : 'Обновите приложение целиком');
  expect(boot.rendered.value).toBeNull();
  expect(state.created).not.toHaveBeenCalled();
  expect(calls).not.toHaveBeenCalled();
  await boot.dispose();
});

it('accepts the exact cohort or a newer native patch and refuses missing/malformed identity', () => {
  const requirements = [{package:'@serafima/assistant-ui',native_min_version:'0.1.1',remote_manifest_schema:'serafima.remote-product/2'}] as const;
  for (const product_version of ['0.1.1','0.1.2','0.2.0']) expect(()=>checkNativeCompatibility(requirements,{product_version})).not.toThrow();
  for (const info of [null,{}, {product_version:'0.1.0'},{product_version:'0.1.1-preview'}]) expect(()=>checkNativeCompatibility(requirements,info)).toThrow();
});

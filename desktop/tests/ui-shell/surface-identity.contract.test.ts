import {expect, it} from 'vitest';
import type {VNode} from 'vue';
import {applyComposition, disposeComposition} from '../../front/src/shell/composition';
import {mountSurfaceContent} from '../../front/src/shell/mount';
import {createNavigation} from '../../front/src/shell/navigation';
import {EMPTY, defaultProfile, makeModule, makeRegistry, makeRuntime} from './fixtures';

it('keeps the declared component surface identity distinct across routes', async () => {
  const owner = {source: 'client' as const, instance_id: 'c1'};
  const module = makeModule({moduleId: 'm1', declarations: ['first', 'second'].map(local_id => ({kind: 'ui.surface' as const, local_id, payload: {title: local_id, presentation: 'route', context_contract: EMPTY, help_ref: null, content: {type: 'component', module_id: 'm1', export_id: 'main', props_contract: EMPTY}}}))});
  const profile = defaultProfile({client_instances: [{instance_id: 'c1', module_id: 'm1', config: {}, bindings: {}}], windows: [{window_id: 'main', root_surface: {owner, kind: 'surface', local_id: 'first'}}], roles: []});
  const runtime = makeRuntime();
  await applyComposition(runtime, makeRegistry([module], profile), profile, null);
  const bridge = {} as never;
  const navigation = createNavigation(runtime, 'main', bridge, () => {});
  try {
    for (const localId of ['first', 'second']) {
      const surface = [...runtime.snapshot!.surfaces.values()].find(entry => entry.localId === localId)!;
      const node = mountSurfaceContent({runtime, windowId: 'main', bridge, navigation}, surface, {}) as VNode;
      expect(node.props?.ctx.mount.surface_ref).toEqual({owner, kind: 'surface', local_id: localId});
      const declarative = mountSurfaceContent({runtime, windowId:'main', bridge, navigation}, {...surface,payload:{...surface.payload,content:{type:'list',title:'Declared route',query_id:'items',rows_field:'items',row_key_field:'id',columns:[],actions:[]}}},{}) as VNode;
      expect(declarative.props?.ctx.surface_ref).toEqual(node.props?.ctx.mount.surface_ref);
    }
  } finally {await disposeComposition(runtime);}
});

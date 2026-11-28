import {defineComponent, h, ref} from 'vue';
import {defineUiModule, useUiContext, type UiModuleDefinition} from '@serafima/ui-sdk';

export const events: string[] = [];
export const retained: Array<() => Promise<unknown>> = [];

const ProgressPanel = defineComponent({
  setup() {
    const ctx = useUiContext();
    const error = ref('');
    const binding = {endpoint: 'primary' as const, instance_id: ctx.owner.instance_id};
    retained.push(() => ctx.query(binding, 'settings', {}));
    ctx.scope.onDispose(() => {events.push('panel-dispose');});
    return () => h('section', {class: 'external-panel'}, [
      h('h2', 'Внешний плагин'),
      h('button', {onClick: () => ctx.navigation.openSurface({kind: 'surface', local_id: 'settings_surface'}, {})}, 'Настройки внешнего плагина'),
      h('button', {onClick: async () => {
        try {await ctx.query(binding, 'fault', {});} catch (reason) {error.value = (reason as Error).message;}
      }}, 'Проверить ошибку'),
      error.value ? h('p', {role: 'alert'}, error.value) : null,
    ]);
  },
});

const ProgressSection = defineComponent({
  setup() {
    const ctx = useUiContext();
    ctx.scope.signal.addEventListener('abort', () => {events.push('extension-abort');}, {once: true});
    ctx.scope.onDispose(() => {events.push('extension-dispose');});
    retained.push(() => ctx.query({endpoint: 'primary', instance_id: ctx.owner.instance_id}, 'settings', {}));
    return () => h('section', {class: 'external-extension'}, [
      h('p', 'Внешний плагин в слоте'),
      h('button', {onClick: () => ctx.navigation.openSurface({kind: 'surface', local_id: 'progress_surface'}, {})}, 'Открыть внешний плагин'),
    ]);
  },
});

export default defineUiModule({
  ui_api: '1',
  module_id: 'serafima-external-consumer-ui',
  components: {
    ProgressPanel: {component: ProgressPanel, props_contract: 'ui.empty.v1', slot_ids: []},
    ProgressSection: {component: ProgressSection, props_contract: 'ui.empty.v1', slot_ids: []},
  },
  slots: {},
  contexts: {},
  context_requires: {},
  client_declarations: [],
  createInstance(ctx) {
    events.push('instance-create');
    ctx.scope.signal.addEventListener('abort', () => {events.push('instance-abort');}, {once: true});
    ctx.scope.onDispose(() => {events.push('instance-scope-dispose');});
    return {state: {}, dispose: () => {events.push('instance-dispose');}};
  },
} satisfies UiModuleDefinition);

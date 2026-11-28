<template>
  <div class="shell" :data-window="boot.windowId" :class="{'shell-with-navigation': boot.navigationEntries.value.length > 1}">
    <nav v-if="!boot.frameActive.value && boot.navigationEntries.value.length > 1" class="shell-navigation" aria-label="Разделы">
      <button v-for="entry in boot.navigationEntries.value" :key="navigationKey(entry)" :data-testid="'ui-navigation-' + entry.localId" :aria-current="isCurrent(entry) ? 'page' : undefined" @click="open(entry)">{{ entry.title }}</button>
      <button data-testid="ui-catalog-refresh" :disabled="boot.refreshing.value" @click="refresh">{{ boot.backendUnavailable.value ? 'Подключиться' : 'Обновить' }}</button>
      <span v-if="boot.backendUnavailable.value" role="status">Сервер недоступен</span>
    </nav>
    <div v-if="boot.rootRendered.value" v-show="boot.frameActive.value || !boot.route.value" class="shell-content" data-testid="ui-root-content">
      <component :is="boot.rootRendered.value" :key="surfaceKey(boot.rootRendered.value)" />
    </div>
    <div v-if="!boot.frameActive.value && boot.route.value && boot.rendered.value" class="shell-content" data-testid="ui-route-content">
      <component :is="boot.rendered.value" :key="surfaceKey(boot.rendered.value)" />
    </div>
    <Unavailable v-if="boot.bootError.value" :reason="boot.bootError.value">
      <button data-testid="ui-boot-refresh" @click="refresh">Повторить</button>
    </Unavailable>
    <p v-else-if="!boot.rootRendered.value" data-testid="ui-booting">Загрузка интерфейса</p>
  </div>
</template>

<script setup lang="ts">
import {onUnmounted} from 'vue';
import type {VNode, VNodeChild} from 'vue';
import type {UiBridge} from '@serafima/ui-sdk';
import {ownerKey} from '@serafima/ui-sdk';
import type {ClientProfile} from './registry';
import {bootShell, type ShellNavigationEntry} from './boot';
import {isTauriRuntime, onOpenSurface} from './product';
import Unavailable from './Unavailable.vue';

const props = defineProps<{windowId?: string; bridge?: UiBridge; profile?: ClientProfile}>();
const boot = bootShell({windowId: props.windowId, bridge: props.bridge, profile: props.profile});
const refresh = () => {
  void boot.refresh();
};
const navigationKey = (entry: ShellNavigationEntry) => `${ownerKey(entry.owner)}/${entry.localId}`;
const isCurrent = (entry: ShellNavigationEntry) => boot.route.value ? navigationKey(entry) === navigationKey(boot.route.value) : entry === boot.navigationEntries.value[0];
const open = (entry: ShellNavigationEntry) => {
  void boot.navigation.openSurfaceFor(entry.owner, {kind: 'surface', local_id: entry.localId}, {}).catch(() => undefined);
};

function surfaceKey(node: VNodeChild | null): string | number | symbol | null {
  const props = node && !Array.isArray(node) ? (node as VNode).props : undefined;
  const key = props && typeof props.mountKey === 'string' ? props.mountKey : undefined;
  return key !== undefined && key !== '' ? key : null;
}
onUnmounted(() => {
  void boot.dispose();
});

if (isTauriRuntime()) {
  let disposed = false;
  let disposeOpenSurface: (() => void) | undefined;
  void onOpenSurface(request => {
    void boot.navigation
      .openSurfaceFor(request.surface.owner as never, {kind: 'surface', local_id: request.surface.local_id}, request.context)
      .catch(() => undefined);
  }).then(dispose => {
    if (disposed) dispose();
    else disposeOpenSurface = dispose;
  });
  onUnmounted(() => {
    disposed = true;
    disposeOpenSurface?.();
  });
}
</script>

<style scoped>
.shell {height: 100%; min-height: 0;}
.shell-with-navigation {display: flex; flex-direction: column;}
.shell-navigation {display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 10px 14px; border-bottom: 1px solid var(--edge, #7776);}
.shell-navigation button {font: inherit; color: inherit; padding: 7px 12px; border: 1px solid transparent; border-radius: 8px; background: transparent; cursor: pointer;}
.shell-navigation button[aria-current] {background: var(--glass, #7772); border-color: var(--edge, #7776);}
.shell-navigation button:focus-visible {outline: 2px solid var(--accent, #5388df); outline-offset: 2px;}
.shell-navigation span {font-size: 0.85em;}
.shell-content {height: 100%; min-height: 0;}
.shell-with-navigation > .shell-content {flex: 1; height: auto; overflow: hidden;}
</style>

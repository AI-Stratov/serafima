import {expect, it} from 'vitest';
import type {UiBridge} from '@serafima/ui-sdk';
import {bootShell} from '../../front/src/shell/boot';
import {parseClientProfile} from '../../front/src/shell/registry';
import {makeCatalog} from './fixtures';

const rejectingBridge = (calls: {reads: number} = {reads: 0}): UiBridge => ({
  catalogGet: () => {
    calls.reads++;
    return Promise.reject(new Error('fixture unavailable'));
  },
  query: () => Promise.reject(new Error('fixture unavailable')),
  command: () => Promise.reject(new Error('fixture unavailable')),
  commandStatus: () => Promise.reject(new Error('fixture unavailable')),
  retryCommand: () => Promise.reject(new Error('fixture unavailable')),
  docsRead: () => Promise.reject(new Error('fixture unavailable')),
  draftRead: () => Promise.reject(new Error('fixture unavailable')),
  draftSave: () => Promise.reject(new Error('fixture unavailable')),
  draftDelete: () => Promise.reject(new Error('fixture unavailable')),
  openSurface: () => Promise.reject(new Error('fixture unavailable')),
});

it('the shipped product profile boots without a schema error', () => {
  expect(() => bootShell({bridge: rejectingBridge()})).not.toThrow();
});

it('with an empty valid local profile boot needs no backend catalog', async () => {
  const calls = {reads: 0};
  const profile = parseClientProfile({version: 1, client_instances: [], windows: [], roles: [], selections: []});
  const boot = bootShell({bridge: rejectingBridge(calls), profile});
  await Promise.resolve();
  expect({rendered: boot.rendered, bootError: boot.bootError, route: boot.route, reads: calls.reads}).toMatchObject({
    rendered: expect.any(Object),
    bootError: expect.any(Object),
    route: expect.any(Object),
    reads: 0,
  });
});

const localProfile = () => parseClientProfile({version: 1, client_instances: [{instance_id: 'local', module_id: 'assistant-ui', config: {}, bindings: {}}], windows: [{window_id: 'main', root_surface: {owner: {source: 'client', instance_id: 'local'}, kind: 'surface', local_id: 'assistant_panel'}}], roles: [], selections: []});

it('boots a compiled local surface when catalogGet would reject', async () => {
  const calls = {reads: 0};
  const boot = bootShell({bridge: rejectingBridge(calls), profile: localProfile()});
  await expect.poll(() => boot.rendered.value).not.toBeNull();
  expect(boot.bootError.value).toBeNull();
  expect(calls.reads).toBe(0);
  await boot.dispose();
});

it.each(['binding', 'root', 'role', 'selection'] as const)('local root survives unavailable catalog while backend %s remains unavailable', async kind => {
  const profile = localProfile();
  const backend = {source: 'backend', endpoint: 'primary', instance_id: 'backend'};
  const changed = parseClientProfile({...profile,
    client_instances: kind === 'binding' ? [{...profile.client_instances[0], bindings: {primary: {endpoint: 'primary', instance_id: 'backend'}}}] : profile.client_instances,
    windows: kind === 'root' ? [{window_id: 'main', root_surface: {owner: backend, kind: 'surface', local_id: 'main'}}] : profile.windows,
    roles: kind === 'role' ? [{role: 'provider', providers: [backend]}] : [],
    selections: kind === 'selection' ? [{slot: {owner: {source: 'client', instance_id: 'local'}, kind: 'slot', local_id: 'content'}, placement: {owner: backend, kind: 'placement', local_id: 'content'}}] : [],
  });
  const calls = {reads: 0};
  const boot = bootShell({bridge: rejectingBridge(calls), profile: changed});
  if (kind === 'root') {
    await expect.poll(() => boot.bootError.value).toBe('fixture unavailable');
    expect(boot.rendered.value).toBeNull();
  } else {
    await expect.poll(() => boot.rootRendered.value).not.toBeNull();
    expect(boot.bootError.value).toBeNull();
    expect(boot.backendUnavailable.value).toBe(true);
    expect(changed.client_instances[0]?.bindings).toEqual(kind === 'binding' ? {primary: {endpoint: 'primary', instance_id: 'backend'}} : {});
  }
  expect(calls.reads).toBe(1);
  await boot.dispose();
});


it('malformed catalog is not converted into a successful offline composition', async () => {
  const profile = parseClientProfile({...localProfile(), client_instances: [{...localProfile().client_instances[0], bindings: {primary: {endpoint: 'primary', instance_id: 'backend'}}}]});
  const bridge = rejectingBridge();
  bridge.catalogGet = async () => ({broken: true}) as never;
  const boot = bootShell({bridge, profile});
  await expect.poll(() => boot.bootError.value).not.toBeNull();
  expect(boot.rootRendered.value).toBeNull();
  expect(boot.backendUnavailable.value).toBe(false);
  await boot.dispose();
});


it('repeated refresh while the catalog is pending shares one read and one composition', async () => {
  let resolve!: (value: ReturnType<typeof makeCatalog>) => void;
  const held = new Promise<ReturnType<typeof makeCatalog>>(yes => {resolve = yes;});
  const calls = {reads: 0};
  const bridge = rejectingBridge();
  bridge.catalogGet = () => {calls.reads++; return held;};
  const profile = parseClientProfile({...localProfile(), client_instances: [{...localProfile().client_instances[0], bindings: {primary: {endpoint: 'primary', instance_id: 'backend'}}}]});
  const boot = bootShell({bridge, profile});
  try {
    const first = boot.refresh();
    const second = boot.refresh();
    expect(calls.reads).toBe(1);
    resolve(makeCatalog({instanceIds: ['backend']}));
    await Promise.all([first, second]);
    expect(calls.reads).toBe(1);
    expect(boot.rootRendered.value).not.toBeNull();
    expect(boot.refreshing.value).toBe(false);
  } finally {
    resolve(makeCatalog({instanceIds: ['backend']}));
    await boot.dispose();
  }
});

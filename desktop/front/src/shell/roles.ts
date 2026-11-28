import type {OwnerRef, UiCatalog} from '@serafima/ui-sdk';
import {UiSdkError} from '@serafima/ui-sdk';
import {ownerMatchesSelector, type ClientProfile} from './registry';

export function resolveRoleOwners(profile: ClientProfile, catalog: UiCatalog | null): Map<string, readonly OwnerRef[]> {
  const clientIds = new Set(profile.client_instances.map(instance => instance.instance_id));
  const owners = new Map<string, OwnerRef[]>();
  for (const role of profile.roles) {
    const seen = new Set<string>();
    const list: OwnerRef[] = [];
    for (const provider of role.providers) {
      if (provider.source === 'client') {
        if (!clientIds.has(provider.instance_id)) {
          throw new UiSdkError('unknown_owner', `role ${role.role} references unknown client instance ${provider.instance_id}`);
        }
        const key = `client:${provider.instance_id}`;
        if (!seen.has(key)) {
          seen.add(key);
          list.push({source: 'client', instance_id: provider.instance_id});
        }
        continue;
      }
      if (!catalog?.instance_ids.includes(provider.instance_id)) {
        throw new UiSdkError('unknown_owner', `role ${role.role} references unknown backend instance ${provider.instance_id}`);
      }
      const key = `backend:${provider.instance_id}`;
      if (!seen.has(key)) {
        seen.add(key);
        list.push({source: 'backend', server_id: catalog.server_id, instance_id: provider.instance_id});
      }
    }
    owners.set(role.role, list);
  }
  return owners;
}

export function roleIncludes(owners: ReadonlyMap<string, readonly OwnerRef[]>, role: string, owner: OwnerRef): boolean {
  return (owners.get(role) ?? []).some(candidate => ownerMatchesSelector(candidate, selectorOf(owner)));
}

function selectorOf(owner: OwnerRef): {source: 'client'; instance_id: string} | {source: 'backend'; endpoint: 'primary'; instance_id: string} {
  return owner.source === 'client' ? {source: 'client', instance_id: owner.instance_id} : {source: 'backend', endpoint: 'primary', instance_id: owner.instance_id};
}

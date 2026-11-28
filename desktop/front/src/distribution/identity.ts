import {UiSdkError} from '@serafima/ui-sdk';
import type {ExpectedIdentity} from './identity.generated';

export type {ExpectedIdentity};

export const FIELDS = [
  'schema',
  'bundle_id',
  'product_id',
  'application_id',
  'product_version',
  'target',
  'mode',
  'profile_id',
  'client_profile_sha256',
  'registry_sha256',
  'frontend_input_sha256',
  'inputs_lock_sha256',
] as const;

const KNOWN = new Set<string>(FIELDS);

export function expectedIdentity(): ExpectedIdentity {
  const value = (globalThis as {DISTRIBUTION_IDENTITY?: ExpectedIdentity}).DISTRIBUTION_IDENTITY;
  if (!value || typeof value !== 'object') {
    throw new UiSdkError('identity_unavailable', 'встроенная expected identity отсутствует');
  }
  return value;
}

export function identityMismatch(expected: Record<string, unknown>, native: unknown): string | null {
  if (typeof native !== 'object' || native === null) {
    return 'native_identity_unavailable';
  }
  const actual = native as Record<string, unknown>;
  for (const field of FIELDS) {
    if (!(field in expected)) {
      return `missing_expected_${field}`;
    }
    if (actual[field] !== expected[field]) {
      return `mismatch_${field}`;
    }
  }
  for (const key of Object.keys(actual)) {
    if (!KNOWN.has(key)) {
      return `unexpected_native_${key}`;
    }
  }
  return null;
}

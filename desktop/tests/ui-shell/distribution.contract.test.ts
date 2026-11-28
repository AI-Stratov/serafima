import {describe, expect, it} from 'vitest';
import {FIELDS, identityMismatch, expectedIdentity} from '../../front/src/distribution/identity';

const native = (...drops: string[]): Record<string, unknown> => {
  const value: Record<string, unknown> = {
    schema: 'serafima.remote-identity/1',
    bundle_id: '0f1e2d3c4b5a69788796a5b4c3d2e1f0',
    product_id: 'ui-base',
    application_id: 'dev.serafima.remote.base',
    product_version: '0.1.0',
    target: 'aarch64-apple-darwin',
    mode: 'remote',
    profile_id: 'ui-base',
    client_profile_sha256: 'a'.repeat(64),
    registry_sha256: 'b'.repeat(64),
    frontend_input_sha256: 'c'.repeat(64),
    inputs_lock_sha256: 'd'.repeat(64),
  };
  for (const field of drops) {
    delete value[field];
  }
  return value;
};

describe('distribution identity gate', () => {
  it('covers exactly the 12 identity fields', () => {
    expect(FIELDS).toHaveLength(12);
    expect(new Set(FIELDS).size).toBe(12);
    expect(identityMismatch(native(), native())).toBeNull();
  });

  it('rejects every field mismatch', () => {
    for (const field of FIELDS) {
      const expected = native();
      const actual = native();
      actual[field] = `${actual[field]}-x`;
      expect(identityMismatch(expected, actual)).toBe(`mismatch_${field}`);
    }
  });

  it('rejects missing field on either side', () => {
    expect(identityMismatch(native('product_id'), native())).toBe('missing_expected_product_id');
    expect(identityMismatch(native(), native('registry_sha256'))).toBe('mismatch_registry_sha256');
  });

  it('rejects unexpected native keys and non-object native', () => {
    const extra = native();
    extra.extra_field = 1;
    expect(identityMismatch(native(), extra)).toBe('unexpected_native_extra_field');
    expect(identityMismatch(native(), null)).toBe('native_identity_unavailable');
    expect(identityMismatch(native(), 'ui-base')).toBe('native_identity_unavailable');
  });
});

describe('expected identity source', () => {
  it('fails closed without the generated global', () => {
    expect(() => expectedIdentity()).toThrow();
  });

  it('returns the generated global when present', () => {
    (globalThis as {DISTRIBUTION_IDENTITY?: unknown}).DISTRIBUTION_IDENTITY = native();
    try {
      expect(expectedIdentity()).toEqual(native());
    } finally {
      delete (globalThis as {DISTRIBUTION_IDENTITY?: unknown}).DISTRIBUTION_IDENTITY;
    }
  });
});

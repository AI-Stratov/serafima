export interface ExpectedIdentity {
  readonly schema: string;
  readonly bundle_id: string;
  readonly product_id: string;
  readonly application_id: string;
  readonly product_version: string;
  readonly target: string;
  readonly mode: string;
  readonly profile_id: string;
  readonly client_profile_sha256: string;
  readonly registry_sha256: string;
  readonly frontend_input_sha256: string;
  readonly inputs_lock_sha256: string;
}

declare global {
  // eslint-disable-next-line no-var
  var DISTRIBUTION_IDENTITY: ExpectedIdentity | undefined;
}

export {};

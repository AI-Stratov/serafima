"""Re-export of SDK credential.v2 protocol types for gateway compatibility."""

from __future__ import annotations

from serafima_plugin_sdk.credential_v2 import (
    CAPABILITY_ID,
    CAPABILITY_SHA256,
    ERRORS,
    FEATURE_PREFIX,
    INSTANCE_ID,
    MUTATE,
    MUTATE_FIELDS,
    OPERATIONS,
    RECEIPT,
    RECEIPT_FIELDS,
    REQUEST_ID,
    REVISION,
    ROUTE_FIELDS,
    CredentialAdapter,
    CredentialDescriptor,
    CredentialMutation,
    CredentialV2,
    TokenStoreCredentialAdapter,
)

__all__ = [
    "CAPABILITY_ID",
    "CAPABILITY_SHA256",
    "ERRORS",
    "FEATURE_PREFIX",
    "INSTANCE_ID",
    "MUTATE",
    "MUTATE_FIELDS",
    "OPERATIONS",
    "RECEIPT",
    "RECEIPT_FIELDS",
    "REQUEST_ID",
    "REVISION",
    "ROUTE_FIELDS",
    "CredentialAdapter",
    "CredentialDescriptor",
    "CredentialMutation",
    "CredentialV2",
    "TokenStoreCredentialAdapter",
]

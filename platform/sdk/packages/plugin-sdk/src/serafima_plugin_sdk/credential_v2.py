"""Capability-bound credential.v2 protocol router and token store adapter."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol, TypeIs, cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError, canonical_json

from .connection_store import ProtectedTokenConnectionStore

FEATURE_PREFIX = "credential.v2."
MUTATE = "credentials.mutate.v2"
RECEIPT = "credentials.receipt.v2"
OPERATIONS = ("replace", "remove")
INSTANCE_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}")
CAPABILITY_ID = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
CAPABILITY_SHA256 = re.compile(r"[0-9a-f]{64}")
REQUEST_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
REVISION = re.compile(r"[a-z][1-9][0-9]{0,12}")
ROUTE_FIELDS = {"instance_id", "capability_sha256", "request_id"}
MUTATE_FIELDS = ROUTE_FIELDS | {"expected_revision", "operation", "secret"}
RECEIPT_FIELDS = ROUTE_FIELDS | {
    "operation",
    "resource_revision",
    "configured",
    "changed",
}
ERRORS = {
    "bad_request": "Некорректные данные подключения",
    "stale_revision": "Подключение изменилось. Обнови его состояние",
    "request_id_conflict": "Запрос подключения уже использован",
    "unsupported": "Операция подключения недоступна",
    "unavailable": "Не удалось подтвердить состояние подключения",
}


def _matches(value: object, pattern: re.Pattern[str]) -> TypeIs[str]:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _error(code: str) -> ServiceError:
    if code not in ERRORS:
        code = "unavailable"
    return ServiceError(code, ERRORS[code], {})


@dataclass(frozen=True, slots=True)
class CredentialDescriptor:
    instance_id: str
    capability_id: str
    max_secret_bytes: int
    operations: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            not _matches(self.instance_id, INSTANCE_ID)
            or not _matches(self.capability_id, CAPABILITY_ID)
            or type(self.max_secret_bytes) is not int
            or not 1 <= self.max_secret_bytes <= 16_384
            or not self.operations
            or self.operations
            != tuple(op for op in OPERATIONS if op in self.operations)
        ):
            raise ConfigError("Некорректное описание операции подключения V2")

    @property
    def sha256(self) -> str:
        encoded = canonical_json(
            {
                "protocol": "credential.v2",
                "instance_id": self.instance_id,
                "capability_id": self.capability_id,
                "max_secret_bytes": self.max_secret_bytes,
                "operations": list(self.operations),
            }
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class CredentialMutation:
    instance_id: str
    capability_sha256: str
    request_id: str
    expected_revision: str
    operation: str
    secret: str | None = field(repr=False)


class CredentialAdapter(Protocol):
    descriptor: CredentialDescriptor

    async def mutate(self, request: CredentialMutation) -> JsonObject: ...

    async def receipt(self, request_id: str) -> JsonObject | None: ...


class TokenStoreCredentialAdapter:
    def __init__(
        self,
        descriptor: CredentialDescriptor,
        store: ProtectedTokenConnectionStore,
    ) -> None:
        self.descriptor = descriptor
        self._store = store

    async def mutate(self, request: CredentialMutation) -> JsonObject:
        return self._store.mutate_token(
            instance_id=request.instance_id,
            capability_sha256=request.capability_sha256,
            request_id=request.request_id,
            expected_revision=request.expected_revision,
            operation=request.operation,
            secret=request.secret,
        )

    async def receipt(self, request_id: str) -> JsonObject | None:
        return self._store.token_receipt(request_id)


class CredentialV2:
    def __init__(self, adapters: Sequence[CredentialAdapter]) -> None:
        self._routes: dict[
            tuple[str, str], tuple[CredentialDescriptor, CredentialAdapter]
        ] = {}
        names = set()
        for adapter in adapters:
            descriptor = adapter.descriptor
            if not isinstance(descriptor, CredentialDescriptor):
                raise ConfigError("Некорректное описание операции подключения V2")
            name = descriptor.instance_id, descriptor.capability_id
            if name in names:
                raise ConfigError("Операция подключения V2 настроена дважды")
            names.add(name)
            self._routes[descriptor.instance_id, descriptor.sha256] = (
                descriptor,
                adapter,
            )

    @property
    def features(self) -> tuple[str, ...]:
        return tuple(sorted(FEATURE_PREFIX + digest for _, digest in self._routes))

    async def handle(self, op: str, payload: JsonObject) -> JsonObject:
        if op not in (MUTATE, RECEIPT):
            raise _error("unsupported")
        if set(payload) != (MUTATE_FIELDS if op == MUTATE else ROUTE_FIELDS):
            raise _error("bad_request")
        instance_id, digest, request_id = (
            payload["instance_id"],
            payload["capability_sha256"],
            payload["request_id"],
        )
        if not _matches(instance_id, INSTANCE_ID) or not _matches(
            digest, CAPABILITY_SHA256
        ):
            raise _error("bad_request")
        route = self._routes.get((instance_id, digest))
        if route is None:
            raise _error("unavailable")
        if not _matches(request_id, REQUEST_ID):
            raise _error("bad_request")
        descriptor, adapter = route
        mutation = None
        if op == MUTATE:
            revision, operation = payload["expected_revision"], payload["operation"]
            if not _matches(revision, REVISION) or not isinstance(operation, str):
                raise _error("bad_request")
            if operation not in descriptor.operations:
                raise _error("unsupported")
            secret = payload["secret"]
            if operation == "replace":
                try:
                    size = len(secret.encode("utf-8")) if isinstance(secret, str) else 0
                except UnicodeEncodeError:
                    raise _error("bad_request") from None
                if not 1 <= size <= descriptor.max_secret_bytes:
                    raise _error("bad_request")
            elif secret is not None:
                raise _error("bad_request")
            mutation = CredentialMutation(
                instance_id,
                digest,
                request_id,
                revision,
                operation,
                cast(str | None, secret),
            )
        try:
            raw = (
                await adapter.receipt(request_id)
                if mutation is None
                else await adapter.mutate(mutation)
            )
        except ServiceError as error:
            raise _error(error.code) from None
        except Exception:
            raise _error("unavailable") from None
        if mutation is None:
            if raw is None:
                return {"status": "not_recorded", "receipt": None}
            return {
                "status": "found",
                "receipt": self._receipt(raw, descriptor, digest, request_id, None),
            }
        return self._receipt(raw, descriptor, digest, request_id, mutation.operation)

    @staticmethod
    def _receipt(
        raw: JsonObject | None,
        descriptor: CredentialDescriptor,
        digest: str,
        request_id: str,
        operation: str | None,
    ) -> JsonObject:
        if not isinstance(raw, dict) or set(raw) != RECEIPT_FIELDS:
            raise _error("unavailable")
        reported, revision, configured, changed = (
            raw["operation"],
            raw["resource_revision"],
            raw["configured"],
            raw["changed"],
        )
        if (
            raw["request_id"] != request_id
            or raw["instance_id"] != descriptor.instance_id
            or raw["capability_sha256"] != digest
            or reported not in descriptor.operations
            or (operation is not None and operation != reported)
            or not _matches(revision, REVISION)
            or type(configured) is not bool
            or configured != (reported == "replace")
            or type(changed) is not bool
        ):
            raise _error("unavailable")
        return {
            "instance_id": descriptor.instance_id,
            "capability_sha256": digest,
            "request_id": request_id,
            "operation": reported,
            "resource_revision": revision,
            "configured": configured,
            "changed": changed,
        }

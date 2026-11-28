"""Service layer and Ingestion Gate validation for serafima.memory.ledger."""

from __future__ import annotations

import re
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError
from serafima_plugin_sdk.contracts.memory import (
    TrustTier,
    validate_engine_cursor_get_input,
    validate_engine_cursor_output,
    validate_engine_cursor_update_input,
    validate_extraction_cache_get_input,
    validate_extraction_cache_output,
    validate_extraction_cache_put_input,
    validate_memory_append_input,
    validate_memory_append_output,
    validate_memory_get_input,
    validate_memory_get_output,
    validate_memory_read_batch_input,
    validate_memory_read_batch_output,
    validate_memory_redact_input,
    validate_memory_redact_output,
)

from serafima_memory_ledger.sanitize import (
    detect_feedback_loop,
    extract_entity_refs,
    mask_secrets,
    strip_invisible_unicode,
)
from serafima_memory_ledger.store import MemoryLedgerStore

_REQ_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_OWNER_UNIT_TYPES = frozenset({"rule", "correction", "observation", "tombstone"})


class MemoryLedgerService:
    """Validates ledger contracts and enforces Ingestion Gate invariants."""

    def __init__(self, store: MemoryLedgerStore) -> None:
        self._store = store

    @staticmethod
    def _wrap_validation(exc: ConfigError) -> ServiceError:
        return ServiceError("bad_request", str(exc), {})

    def append(
        self, payload: JsonObject, *, request_id: str | None = None
    ) -> JsonObject:
        try:
            checked = validate_memory_append_input(payload, "input")
        except ConfigError as exc:
            raise self._wrap_validation(exc) from exc

        provenance = dict(cast("dict[str, object]", checked.get("provenance") or {}))
        raw_body = cast(str, checked["body_raw"])
        if detect_feedback_loop(raw_body, provenance):
            raise ServiceError(
                "feedback_loop_rejected",
                "Запрещена повторная запись извлечённой памяти (обнаружен recall_tag)",
                {},
            )

        cleaned_body, unicode_stripped = strip_invisible_unicode(raw_body)
        masked_body, masked_kinds = mask_secrets(cleaned_body)
        masked_body = masked_body.strip()
        if not masked_body:
            raise ServiceError(
                "bad_request",
                "body_raw стал пустым после очистки невидимых символов",
                {},
            )

        if unicode_stripped:
            provenance["unicode_sanitized"] = True
        if masked_kinds:
            provenance["secrets_masked"] = ",".join(masked_kinds)

        source_uri = cast(str, checked["source_uri"])
        external_id = cast(str, checked["external_id"])
        provided_refs = cast("list[dict[str, str]]", checked.get("entity_refs") or [])
        entity_refs = extract_entity_refs(
            masked_body, source_uri, external_id, provided_refs
        )

        result = self._store.append(
            unit_type=cast(str, checked["unit_type"]),
            occurred_at=cast(int | None, checked.get("occurred_at")),
            valid_until=cast(int | None, checked.get("valid_until")),
            trust_tier=cast(TrustTier, checked["trust_tier"]),
            content_role=cast(str, checked["content_role"]),
            source_system=cast(str, checked["source_system"]),
            source_uri=source_uri,
            external_id=external_id,
            author_id=cast(str | None, checked.get("author_id")),
            idempotency_key=cast(str | None, checked.get("idempotency_key")),
            target_unit_id=cast(str | None, checked.get("target_unit_id")),
            supersedes_key=cast(str | None, checked.get("supersedes_key")),
            entity_refs=entity_refs,
            provenance=provenance,
            body_raw=masked_body,
            request_id=request_id,
        )
        return validate_memory_append_output(result, "output")

    def append_owner(self, payload: JsonObject) -> JsonObject:
        """Append explicitly confirmed owner record via ui_catalog command."""
        if not isinstance(payload, dict):
            raise ServiceError("bad_request", "input должен быть объектом", {})
        allowed = {
            "request_id",
            "unit_type",
            "body_raw",
            "source_uri",
            "external_id",
            "target_unit_id",
            "supersedes_key",
            "valid_until",
            "author_id",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ServiceError(
                "bad_request",
                f"неизвестные поля input: {', '.join(sorted(unknown))}",
                {},
            )
        req_id = payload.get("request_id")
        if req_id is not None and (
            not isinstance(req_id, str) or _REQ_ID_RE.fullmatch(req_id) is None
        ):
            raise ServiceError(
                "bad_request", "request_id содержит недопустимые символы", {}
            )
        unit_type = payload.get("unit_type")
        if not isinstance(unit_type, str) or unit_type not in _OWNER_UNIT_TYPES:
            raise ServiceError(
                "bad_request",
                "unit_type должен быть rule, correction, observation или tombstone",
                {},
            )
        body_raw = payload.get("body_raw")
        if not isinstance(body_raw, str) or not body_raw.strip():
            raise ServiceError("bad_request", "body_raw обязателен", {})
        ext_id = payload.get("external_id") or (
            f"ui:{req_id}" if isinstance(req_id, str) else f"ui:{unit_type}"
        )
        append_payload: JsonObject = {
            "unit_type": unit_type,
            "trust_tier": "user_explicit",
            "content_role": "human_user",
            "source_system": "user_ui",
            "source_uri": payload.get("source_uri") or "ui://memory/owner",
            "external_id": ext_id,
            "body_raw": body_raw,
        }
        for opt in ("target_unit_id", "supersedes_key", "valid_until", "author_id"):
            if opt in payload and payload[opt] is not None:
                append_payload[opt] = payload[opt]
        return self.append(append_payload, request_id=cast(str | None, req_id))

    def read_batch(self, payload: JsonObject) -> JsonObject:
        try:
            checked = validate_memory_read_batch_input(payload, "input")
        except ConfigError as exc:
            raise self._wrap_validation(exc) from exc
        result = self._store.read_batch(
            after_seq=cast(int, checked["after_seq"]),
            limit=cast(int, checked["limit"]),
        )
        return validate_memory_read_batch_output(result, "output")

    def list_units(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict):
            raise ServiceError("bad_request", "input должен быть объектом", {})
        allowed = {
            "scope",
            "kind",
            "entity",
            "query",
            "include_revoked",
            "include_redacted",
            "before_seq",
            "limit",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ServiceError(
                "bad_request",
                f"неизвестные поля input: {', '.join(sorted(unknown))}",
                {},
            )
        scope = payload.get("scope")
        if scope is not None and (
            not isinstance(scope, str) or not scope.strip() or len(scope) > 128
        ):
            raise ServiceError("bad_request", "scope должен быть строкой 1..128", {})
        kind = payload.get("kind")
        if kind is not None and (
            not isinstance(kind, str) or kind not in _OWNER_UNIT_TYPES
        ):
            raise ServiceError(
                "bad_request",
                "kind должен быть observation, correction, rule или tombstone",
                {},
            )
        entity = payload.get("entity")
        if entity is not None and (
            not isinstance(entity, str) or not entity.strip() or len(entity) > 256
        ):
            raise ServiceError("bad_request", "entity должен быть строкой 1..256", {})
        query = payload.get("query")
        if query is not None and (
            not isinstance(query, str) or not query.strip() or len(query) > 500
        ):
            raise ServiceError("bad_request", "query должен быть строкой 1..500", {})
        include_revoked = payload.get("include_revoked", False)
        if not isinstance(include_revoked, bool):
            raise ServiceError("bad_request", "include_revoked должен быть булевым", {})
        include_redacted = payload.get("include_redacted", False)
        if not isinstance(include_redacted, bool):
            raise ServiceError(
                "bad_request", "include_redacted должен быть булевым", {}
            )
        before_seq = payload.get("before_seq")
        if before_seq is not None and (
            isinstance(before_seq, bool)
            or not isinstance(before_seq, int)
            or before_seq < 1
        ):
            raise ServiceError("bad_request", "before_seq должен быть целым >= 1", {})
        limit = payload.get("limit", 20)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            raise ServiceError("bad_request", "limit должен быть целым 1..100", {})
        return self._store.list_units(
            scope=cast(str | None, scope),
            kind=cast(str | None, kind),
            entity=cast(str | None, entity),
            query=cast(str | None, query),
            include_revoked=include_revoked,
            include_redacted=include_redacted,
            before_seq=cast(int | None, before_seq),
            limit=limit,
        )

    def revoke(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict):
            raise ServiceError("bad_request", "input должен быть объектом", {})
        allowed = {"request_id", "unit_id", "reason", "author_id"}
        unknown = set(payload) - allowed
        if unknown:
            raise ServiceError(
                "bad_request",
                f"неизвестные поля input: {', '.join(sorted(unknown))}",
                {},
            )
        req_id = payload.get("request_id")
        if req_id is not None and (
            not isinstance(req_id, str) or _REQ_ID_RE.fullmatch(req_id) is None
        ):
            raise ServiceError(
                "bad_request", "request_id содержит недопустимые символы", {}
            )
        unit_id = payload.get("unit_id")
        if not isinstance(unit_id, str) or not unit_id.strip() or len(unit_id) > 128:
            raise ServiceError("bad_request", "unit_id должен быть строкой 1..128", {})
        reason_raw = payload.get("reason", "Отозвано владельцем")
        if (
            not isinstance(reason_raw, str)
            or not reason_raw.strip()
            or len(reason_raw) > 500
        ):
            raise ServiceError("bad_request", "reason должен быть строкой 1..500", {})
        author_id = payload.get("author_id")
        if author_id is not None and (
            not isinstance(author_id, str)
            or not author_id.strip()
            or len(author_id) > 256
        ):
            raise ServiceError(
                "bad_request", "author_id должен быть строкой 1..256", {}
            )
        return self._store.revoke(
            unit_id=unit_id.strip(),
            reason=reason_raw.strip(),
            author_id=cast(str | None, author_id),
            request_id=cast(str | None, req_id),
        )

    def get_unit(self, payload: JsonObject) -> JsonObject:
        try:
            checked = validate_memory_get_input(payload, "input")
        except ConfigError as exc:
            raise self._wrap_validation(exc) from exc
        return validate_memory_get_output(
            self._store.get_unit(cast(str, checked["unit_id"])), "output"
        )

    def redact(self, payload: JsonObject) -> JsonObject:
        try:
            checked = validate_memory_redact_input(payload, "input")
        except ConfigError as exc:
            raise self._wrap_validation(exc) from exc
        result = self._store.redact(
            target_unit_id=cast(str, checked["target_unit_id"]),
            reason=cast(str, checked["reason"]),
            author_id=cast(str | None, checked.get("author_id")),
            request_id=cast(str | None, checked.get("request_id")),
        )
        return validate_memory_redact_output(result, "output")

    def status(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict) or payload:
            raise ServiceError("bad_request", "Ожидается пустой объект input", {})
        return self._store.status()

    def cursor_get(self, payload: JsonObject) -> JsonObject:
        try:
            checked = validate_engine_cursor_get_input(payload, "input")
        except ConfigError as exc:
            raise self._wrap_validation(exc) from exc
        return validate_engine_cursor_output(
            self._store.get_cursor(cast(str, checked["engine_id"])), "output"
        )

    def cursor_update(self, payload: JsonObject) -> JsonObject:
        try:
            checked = validate_engine_cursor_update_input(payload, "input")
        except ConfigError as exc:
            raise self._wrap_validation(exc) from exc
        result = self._store.update_cursor(
            engine_id=cast(str, checked["engine_id"]),
            schema_version=cast(int, checked["schema_version"]),
            last_applied_seq=cast(int, checked["last_applied_seq"]),
            watermark_ts=cast(int, checked["watermark_ts"]),
            status=cast(str, checked["status"]),
            config_hash=cast(str, checked["config_hash"]),
            error_detail=cast(str | None, checked.get("error_detail")),
        )
        return validate_engine_cursor_output(result, "output")

    def cache_get(self, payload: JsonObject) -> JsonObject:
        try:
            checked = validate_extraction_cache_get_input(payload, "input")
        except ConfigError as exc:
            raise self._wrap_validation(exc) from exc
        result = self._store.cache_get(
            content_hash=cast(str, checked["content_hash"]),
            extractor_kind=cast(str, checked["extractor_kind"]),
            model_id=cast(str, checked["model_id"]),
            prompt_version=cast(str, checked["prompt_version"]),
        )
        return validate_extraction_cache_output(result, "output")

    def cache_put(self, payload: JsonObject) -> JsonObject:
        try:
            checked = validate_extraction_cache_put_input(payload, "input")
        except ConfigError as exc:
            raise self._wrap_validation(exc) from exc
        result = self._store.cache_put(
            content_hash=cast(str, checked["content_hash"]),
            extractor_kind=cast(str, checked["extractor_kind"]),
            model_id=cast(str, checked["model_id"]),
            prompt_version=cast(str, checked["prompt_version"]),
            payload_b64=cast(str, checked["payload_b64"]),
            token_cost_in=cast(int, checked.get("token_cost_in", 0)),
            token_cost_out=cast(int, checked.get("token_cost_out", 0)),
        )
        return validate_extraction_cache_output(result, "output")

    def lookup_request(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict) or set(payload) != {"request_id"}:
            raise ServiceError(
                "bad_request", "Ожидается единственное поле request_id", {}
            )
        req_id = payload.get("request_id")
        if not isinstance(req_id, str) or _REQ_ID_RE.fullmatch(req_id) is None:
            raise ServiceError("bad_request", "request_id обязателен", {})
        return self._store.lookup_request(req_id)

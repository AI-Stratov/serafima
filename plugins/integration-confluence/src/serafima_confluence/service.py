"""Application logic for Confluence read-only search and page resolution."""

from __future__ import annotations

import hashlib

from serafima_plugin_api import CallContext, JsonObject, ServiceError
from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
from serafima_plugin_sdk.contracts.memory import MEMORY_RECALL_TAG_PREFIX

from serafima_confluence.connection import ManagedConfluenceConnectionStore
from serafima_confluence.contracts import (
    ConfluenceConfig,
    validate_page_get_input,
    validate_request_lookup_input,
    validate_search_input,
    validate_status_input,
)
from serafima_confluence.http_client import ConfluenceHttpClient

MAX_MEMORY_EXCERPT_CHARS = 1200


def _clip_memory_text(text: str, limit: int = MAX_MEMORY_EXCERPT_CHARS) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 3:
        return cleaned[:limit]
    return f"{cleaned[: limit - 3].rstrip()}..."


def _build_page_memory_payload(page: JsonObject) -> JsonObject | None:
    page_id = str(page.get("page_id") or "").strip()
    if not page_id:
        return None
    title = str(page.get("title") or "").strip()
    text = str(page.get("text") or "").strip()
    if not title and not text:
        return None
    if MEMORY_RECALL_TAG_PREFIX in title or MEMORY_RECALL_TAG_PREFIX in text:
        return None

    raw_space = page.get("space")
    space = (
        raw_space.strip() if isinstance(raw_space, str) and raw_space.strip() else None
    )
    updated = str(page.get("updated") or "").strip()
    raw_url = page.get("url")
    source_uri = (
        raw_url.strip()
        if isinstance(raw_url, str) and raw_url.strip()
        else f"confluence://page/{page_id}"
    )

    if space and title:
        header = f"Confluence [{space}] {title} (page {page_id})"
    elif title:
        header = f"Confluence {title} (page {page_id})"
    elif space:
        header = f"Confluence [{space}] page {page_id}"
    else:
        header = f"Confluence page {page_id}"

    raw_body = f"{header}\n{text}" if text else header
    body_raw = _clip_memory_text(raw_body, MAX_MEMORY_EXCERPT_CHARS)
    if not body_raw:
        return None

    entity_refs: list[JsonObject] = [
        {"type": "confluence_page", "id": page_id, "raw": f"confluence:{page_id}"}
    ]
    if space is not None:
        entity_refs.append({"type": "space", "id": space, "raw": f"space:{space}"})

    source_ref = f"confluence:{space}:{page_id}" if space else f"confluence:{page_id}"
    provenance: JsonObject = {
        "source_ref": source_ref,
        "page_id": page_id,
        "scope": space or "confluence",
    }
    if title:
        provenance["title"] = title[:200]
    if space is not None:
        provenance["space"] = space
    if updated:
        provenance["updated"] = updated

    normalized_hash = hashlib.sha256(
        " ".join(body_raw.split()).encode("utf-8")
    ).hexdigest()
    idempotency_key = hashlib.sha256(
        f"confluence|page|{page_id}|{updated}|{normalized_hash}".encode("utf-8")
    ).hexdigest()

    return {
        "unit_type": "observation",
        "trust_tier": "system_of_record",
        "content_role": "artifact",
        "source_system": "confluence",
        "source_uri": source_uri,
        "external_id": f"confluence:page:{page_id}",
        "idempotency_key": idempotency_key,
        "supersedes_key": f"confluence:page:{page_id}",
        "entity_refs": entity_refs,
        "provenance": provenance,
        "body_raw": body_raw,
    }


class ConfluenceService:
    def __init__(
        self,
        config: ConfluenceConfig,
        client: ConfluenceHttpClient,
        *,
        connection_store: ManagedConfluenceConnectionStore | None = None,
        memory_ledger: MemoryLedgerClient | None = None,
    ) -> None:
        self._config = config
        self._client = client
        self._connection_store = connection_store
        self._memory_ledger = memory_ledger

    def _sync_runtime(self) -> tuple[str | None, str | None]:
        if self._connection_store is None:
            return self._config.base_url, self._config.default_space
        snap = self._connection_store.snapshot()
        self._client.configure_runtime(snap.base_url, snap.token, snap.ca_file)
        return snap.base_url, snap.default_space or self._config.default_space

    async def _record_page_memory(
        self, page: JsonObject, context: CallContext | None
    ) -> None:
        if self._memory_ledger is None:
            return
        mem_payload = _build_page_memory_payload(page)
        if mem_payload is None:
            return
        try:
            await self._memory_ledger.append(mem_payload, context)
        except Exception:
            pass

    async def get_page(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        page_id = validate_page_get_input(payload)
        self._sync_runtime()
        page = await self._client.get_page(page_id)
        await self._record_page_memory(page, context)
        return page

    async def search(self, payload: JsonObject) -> JsonObject:
        query, space, limit = validate_search_input(payload)
        _, default_space = self._sync_runtime()
        effective_space = space or default_space
        pages = await self._client.search(query, space=effective_space, limit=limit)
        return {"pages": pages}

    async def check_connection(self, payload: JsonObject) -> JsonObject:
        validate_status_input(payload)
        self._sync_runtime()
        return await self._client.check_connection()

    def connection_status(self, payload: JsonObject) -> JsonObject:
        validate_status_input(payload)
        if self._connection_store is not None:
            return self._connection_store.public_status()
        has_token = self._client.has_token
        return {
            "managed": False,
            "configured": bool(self._config.base_url and has_token),
            "token_configured": has_token,
            "base_url": self._config.base_url,
            "ca_file": self._config.ca_file,
            "default_space": self._config.default_space,
            "token_revision": "c1",
            "settings_revision": "s1",
        }

    def update_settings(self, payload: JsonObject) -> JsonObject:
        if self._connection_store is None:
            raise ServiceError(
                "unsupported", "Динамическая настройка Confluence не включена", {}
            )
        return self._connection_store.update_settings(payload)

    def lookup_settings_request(self, payload: JsonObject) -> JsonObject:
        request_id = validate_request_lookup_input(payload)
        if self._connection_store is None:
            return {"status": "not_recorded"}
        return self._connection_store.settings_request(request_id)

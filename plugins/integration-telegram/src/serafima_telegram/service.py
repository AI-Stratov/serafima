"""Application logic for strict read-only Telegram ingestion, digests, and search."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from serafima_plugin_api import CallContext, JsonObject, JsonValue, ServiceError
from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
from serafima_plugin_sdk.contracts.memory import MEMORY_RECALL_TAG_PREFIX

from serafima_telegram.client import TelegramMessage, TelegramReadOnlyReader
from serafima_telegram.connection import ManagedTelegramConnectionStore
from serafima_telegram.contracts import (
    CREDENTIAL_ID,
    CREDENTIAL_INSTANCE_ID,
    DEDICATED_SESSION_WARNING,
    AllowedChat,
    SessionBackendName,
    TelegramConfig,
    load_env_secret,
    normalize_chat_id,
    parse_session_secret,
    validate_digest_input,
    validate_poll_input,
    validate_request_lookup_input,
    validate_search_input,
    validate_status_input,
)
from serafima_telegram.store import DeliveryKind, TelegramStore

PluginCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]

_QUESTION_MARKER_RE = re.compile(
    r"(?:^|[\s,:;!(])(?:подскажи|подскажите|можешь|можете|помоги|помогите|"
    r"уточни|уточните|посмотри|посмотрите|can you|could you|would you)\b",
    re.IGNORECASE,
)


def _contains_recall_tag(*values: object) -> bool:
    for value in values:
        if isinstance(value, str) and MEMORY_RECALL_TAG_PREFIX in value.lower():
            return True
    return False


def _sanitize_text(text: str, max_chars: int = 2000) -> str:
    cleaned = text.replace("\u2014", "-").replace("\u2013", "-").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 3:
        return cleaned[:max_chars]
    return f"{cleaned[: max_chars - 3].rstrip()}..."


def _matches_handle(text: str, handle: str) -> bool:
    lowered_text = text.casefold()
    lowered_handle = handle.strip().casefold()
    if not lowered_handle:
        return False
    if lowered_handle.startswith("@"):
        pattern = re.compile(
            rf"(?<![a-z0-9_]){re.escape(lowered_handle)}(?![a-z0-9_])",
            re.IGNORECASE,
        )
        return pattern.search(lowered_text) is not None
    pattern = re.compile(
        rf"(?<!\w){re.escape(lowered_handle)}(?!\w)",
        re.IGNORECASE,
    )
    return pattern.search(lowered_text) is not None


def detect_urgent_reason(
    msg: TelegramMessage, mention_handles: Sequence[str]
) -> str | None:
    if msg.outgoing:
        return None
    if msg.mentioned:
        return "Упоминание в Telegram"
    for handle in mention_handles:
        if _matches_handle(msg.text, handle):
            return f"Упоминание {handle} в Telegram"[:200]
    if msg.private_incoming and (
        "?" in msg.text or _QUESTION_MARKER_RE.search(msg.text) is not None
    ):
        return "Прямой вопрос в Telegram"
    return None


def resolve_allowed_chat(
    msg: TelegramMessage, allowed_map: dict[str, AllowedChat]
) -> AllowedChat | None:
    if not allowed_map:
        return None
    try:
        norm_id = normalize_chat_id(msg.chat_id)
    except ServiceError:
        norm_id = None
    if norm_id is not None and norm_id in allowed_map:
        return allowed_map[norm_id]
    if msg.chat_username:
        try:
            norm_user = normalize_chat_id(msg.chat_username)
        except ServiceError:
            norm_user = None
        if norm_user is not None and norm_user in allowed_map:
            return allowed_map[norm_user]
    return None


@dataclass(frozen=True, slots=True)
class _RuntimeSnapshot:
    api_id: int | None
    api_hash: str | None = field(repr=False)
    session_backend: SessionBackendName
    session_name: str
    session_string: str | None = field(repr=False)
    backend_dsn: str | None = field(repr=False)
    poll_interval_seconds: int
    mention_handles: tuple[str, ...]
    allowed_chats: tuple[AllowedChat, ...]
    token_configured: bool


class TelegramService:
    def __init__(
        self,
        config: TelegramConfig,
        client: TelegramReadOnlyReader,
        store: TelegramStore,
        *,
        state_dir: Path | None = None,
        connection_store: ManagedTelegramConnectionStore | None = None,
        on_config_changed: Callable[[], None] | None = None,
        suggestions_publish: PluginCaller | None = None,
        suggestions_task: PluginCaller | None = None,
        memory_ledger: MemoryLedgerClient | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._config = config
        self._client = client
        self._store = store
        self._state_dir = state_dir
        self._connection_store = connection_store
        self._on_config_changed = on_config_changed
        self._suggestions_publish = suggestions_publish
        self._suggestions_task = suggestions_task
        self._memory_ledger = memory_ledger
        self._now_fn = now_fn

    def _now(self) -> datetime:
        return self._now_fn() if self._now_fn is not None else datetime.now(UTC)

    def _fallback_env_secrets(self) -> tuple[str | None, str | None]:
        api_hash = (
            load_env_secret(self._config.api_hash_env, allow_missing=True)
            if self._config.api_hash_env is not None
            else None
        )
        session_string = (
            load_env_secret(self._config.session_string_env, allow_missing=True)
            if self._config.session_string_env is not None
            else None
        )
        return api_hash, session_string

    def _sync_runtime(self) -> _RuntimeSnapshot:
        env_hash, env_session = self._fallback_env_secrets()
        effective_dir: Path | None
        if self._connection_store is not None:
            snap = self._connection_store.snapshot()
            creds = parse_session_secret(
                snap.secret_payload,
                fallback_api_hash=env_hash,
                fallback_session_string=env_session,
            )
            effective_dir = self._connection_store.directory
            runtime = _RuntimeSnapshot(
                api_id=snap.api_id if snap.api_id is not None else self._config.api_id,
                api_hash=creds.api_hash,
                session_backend=snap.session_backend,
                session_name=snap.session_name,
                session_string=creds.session_string,
                backend_dsn=snap.backend_dsn,
                poll_interval_seconds=snap.poll_interval_seconds,
                mention_handles=snap.mention_handles,
                allowed_chats=snap.allowed_chats,
                token_configured=snap.secret_payload is not None,
            )
        else:
            effective_dir = self._state_dir
            runtime = _RuntimeSnapshot(
                api_id=self._config.api_id,
                api_hash=env_hash,
                session_backend=self._config.session_backend,
                session_name=self._config.session_name,
                session_string=env_session,
                backend_dsn=self._config.backend_dsn,
                poll_interval_seconds=self._config.poll_interval_seconds,
                mention_handles=self._config.mention_handles,
                allowed_chats=self._config.allowed_chats,
                token_configured=bool(env_session or env_hash),
            )
        self._client.configure_runtime(
            api_id=runtime.api_id,
            api_hash=runtime.api_hash,
            session_backend=runtime.session_backend,
            session_name=runtime.session_name,
            session_string=runtime.session_string,
            backend_dsn=runtime.backend_dsn,
            state_dir=effective_dir,
        )
        return runtime

    def _message_memory(
        self,
        *,
        allowed_chat: AllowedChat,
        msg: TelegramMessage,
        sanitized_text: str,
    ) -> JsonObject | None:
        if self._memory_ledger is None:
            return None
        if _contains_recall_tag(
            msg.text, sanitized_text, msg.chat_title, msg.sender_name, msg.message_url
        ):
            return None
        chat_label = allowed_chat.title or msg.chat_title or allowed_chat.chat_id
        sender = msg.sender_name or msg.sender_handle or "unknown"
        safe_chat = allowed_chat.dedupe_chat_key
        body = _sanitize_text(
            f"Telegram [{chat_label}] {sender}: {sanitized_text}", 2400
        )
        if not body:
            return None
        source_uri = (
            msg.message_url
            if msg.message_url
            else f"telegram://chat/{safe_chat}/msg/{msg.message_id}"
        )
        content_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
        idem = hashlib.sha256(
            f"telegram:msg:{safe_chat}:{msg.message_id}:{content_hash}".encode("utf-8")
        ).hexdigest()
        entity_refs: list[JsonObject] = [
            {
                "type": "telegram_chat",
                "id": safe_chat,
                "raw": chat_label[:200],
            }
        ]
        author_id = msg.sender_handle or msg.sender_name or None
        if author_id:
            entity_refs.append(
                {
                    "type": "person",
                    "id": author_id.lstrip("@").lower()[:200],
                    "raw": author_id[:200],
                }
            )
        payload: JsonObject = {
            "unit_type": "observation",
            "trust_tier": "team_peer",
            "content_role": "human_peer",
            "source_system": "telegram",
            "source_uri": source_uri,
            "external_id": f"telegram:{safe_chat}:{msg.message_id}",
            "idempotency_key": idem,
            "occurred_at": max(0, int(msg.occurred_at_ms)),
            "entity_refs": cast(list[JsonValue], entity_refs),
            "provenance": {
                "source": "telegram",
                "chat_id": allowed_chat.chat_id,
                "chat_title": chat_label[:128],
                "chat_mode": allowed_chat.mode,
                "message_id": int(msg.message_id),
                "scope": f"telegram:{safe_chat}",
            },
            "body_raw": body,
        }
        if author_id:
            payload["author_id"] = author_id[:200]
        return payload

    def _urgent_card(
        self,
        *,
        allowed_chat: AllowedChat,
        msg: TelegramMessage,
        sanitized_text: str,
        why_now: str,
    ) -> JsonObject | None:
        if self._suggestions_publish is None:
            return None
        chat_label = allowed_chat.title or msg.chat_title or allowed_chat.chat_id
        sender = msg.sender_name or msg.sender_handle or "unknown"
        safe_chat = allowed_chat.dedupe_chat_key
        dedupe_key = f"telegram:{safe_chat}:{msg.message_id}"
        revision_digest = hashlib.sha256(
            f"{dedupe_key}|{sanitized_text}|{why_now}".encode("utf-8")
        ).hexdigest()[:24]
        source_uri = (
            msg.message_url
            if msg.message_url
            else f"telegram://chat/{safe_chat}/msg/{msg.message_id}"
        )
        actions: list[JsonObject]
        if msg.message_url:
            actions = [
                {
                    "kind": "open_url",
                    "label": "Открыть в Telegram",
                    "url": msg.message_url,
                }
            ]
        else:
            actions = [
                {
                    "kind": "prefill_prompt",
                    "label": "Собрать дайджест чата",
                    "prompt": f"Сделай краткую сводку по чату Telegram {chat_label} ({allowed_chat.chat_id})",
                }
            ]
        title = _sanitize_text(f"Telegram [{chat_label}]: {sender}", 80)
        summary = _sanitize_text(sanitized_text, 500)
        card_payload: JsonObject = {
            "dedupe_key": dedupe_key,
            "revision_key": f"rev-{revision_digest}",
            "source_kind": "telegram",
            "project_key": f"telegram-{safe_chat}"[:128],
            "urgency": "urgent",
            "title": title,
            "summary": summary,
            "why_now": _sanitize_text(why_now, 200),
            "evidence_links": [
                {
                    "label": f"{chat_label} #{msg.message_id}"[:128],
                    "url": source_uri,
                }
            ],
            "actions": cast(list[JsonValue], actions),
            "update_quiet_summary": False,
        }
        return card_payload

    async def _deliver_pending(
        self, chats: Sequence[AllowedChat], context: CallContext | None
    ) -> tuple[int, int]:
        recorded = published = 0
        for chat in chats:
            for item in self._store.pending_deliveries(chat.chat_id):
                try:
                    if item.kind == "memory" and self._memory_ledger is not None:
                        await self._memory_ledger.append(item.payload, context)
                        recorded += 1
                    elif (
                        item.kind == "card"
                        and chat.mode == "urgent"
                        and self._suggestions_publish is not None
                    ):
                        await self._suggestions_publish(item.payload, context)
                        published += 1
                except Exception as exc:
                    raise ServiceError(
                        "telegram_delivery_failed",
                        "Не удалось доставить сообщение из Telegram",
                        {},
                    ) from exc
                self._store.acknowledge(item)
        return recorded, published

    def _ingest_batch(
        self,
        messages: Sequence[TelegramMessage],
        *,
        runtime: _RuntimeSnapshot,
    ) -> dict[str, int]:
        allowed_map = {chat.chat_id: chat for chat in runtime.allowed_chats}
        stats = {
            "ingested": 0,
            "urgent_published": 0,
            "memory_recorded": 0,
            "dropped_disallowed": 0,
            "skipped_duplicate": 0,
        }
        for msg in messages:
            allowed_chat = resolve_allowed_chat(msg, allowed_map)
            if allowed_chat is None:
                stats["dropped_disallowed"] += 1
                continue
            sanitized_text = _sanitize_text(msg.text, self._config.max_message_chars)
            if not sanitized_text:
                continue
            chat_title = allowed_chat.title or msg.chat_title or allowed_chat.chat_id
            sender_name = msg.sender_name or msg.sender_handle or "unknown"
            deliveries: list[tuple[DeliveryKind, JsonObject]] = []
            memory = self._message_memory(
                allowed_chat=allowed_chat, msg=msg, sanitized_text=sanitized_text
            )
            if memory is not None:
                deliveries.append(("memory", memory))
            if allowed_chat.mode == "urgent":
                reason = detect_urgent_reason(msg, runtime.mention_handles)
                if reason:
                    card = self._urgent_card(
                        allowed_chat=allowed_chat,
                        msg=msg,
                        sanitized_text=sanitized_text,
                        why_now=reason,
                    )
                    if card is not None:
                        deliveries.append(("card", card))
            is_new = self._store.save_message(
                chat_id=allowed_chat.chat_id,
                message_id=msg.message_id,
                chat_title=chat_title,
                chat_mode=allowed_chat.mode,
                sender_name=sender_name,
                sender_handle=msg.sender_handle,
                text=sanitized_text,
                occurred_at_ms=msg.occurred_at_ms,
                mentioned=msg.mentioned,
                message_url=msg.message_url,
                deliveries=deliveries,
            )
            if not is_new:
                stats["skipped_duplicate"] += 1
                continue
            stats["ingested"] += 1

        return stats

    async def ingest_messages(
        self,
        messages: Sequence[TelegramMessage],
        context: CallContext | None = None,
    ) -> JsonObject:
        runtime = self._sync_runtime()
        stats = self._ingest_batch(messages, runtime=runtime)
        stats["memory_recorded"], stats["urgent_published"] = (
            await self._deliver_pending(runtime.allowed_chats, context)
        )
        return cast(JsonObject, stats)

    async def _notify_task(self, action: str, context: CallContext | None) -> None:
        if self._suggestions_task is None:
            return
        payload: JsonObject = (
            {
                "action": "start",
                "task_id": "telegram-poll",
                "source_kind": "telegram",
                "label": "Проверяю разрешённые чаты Telegram",
            }
            if action == "start"
            else {"action": "finish", "task_id": "telegram-poll"}
        )
        try:
            await self._suggestions_task(payload, context)
        except Exception:
            pass

    async def poll_once(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        request_id = validate_poll_input(payload)
        poll_key = f"poll:{request_id}" if request_id is not None else None
        if poll_key is not None:
            cached = self._store.lookup_receipt(poll_key)
            if cached["found"]:
                return cast(JsonObject, cached["receipt"])

        runtime = self._sync_runtime()
        if not runtime.allowed_chats:
            result: JsonObject = {
                "polled_chats": 0,
                "ingested": 0,
                "urgent_published": 0,
                "memory_recorded": 0,
                "dropped_disallowed": 0,
            }
            self._store.record_poll(
                polled_chats=0,
                ingested=0,
                urgent_published=0,
                memory_recorded=0,
                dropped_disallowed=0,
            )
            if poll_key is not None:
                self._store.save_receipt(poll_key, result)
            return result

        await self._notify_task("start", context)
        try:
            totals = {
                "polled_chats": 0,
                "ingested": 0,
                "urgent_published": 0,
                "memory_recorded": 0,
                "dropped_disallowed": 0,
            }
            totals["memory_recorded"], totals["urgent_published"] = (
                await self._deliver_pending(runtime.allowed_chats, context)
            )
            for chat in runtime.allowed_chats:
                min_id = self._store.get_cursor(chat.chat_id)
                fetched = await self._client.fetch_messages(
                    chat.chat_id,
                    min_id=min_id,
                    limit=self._config.max_messages_per_chat,
                )
                totals["polled_chats"] += 1
                batch_stats = self._ingest_batch(fetched, runtime=runtime)
                totals["ingested"] += batch_stats["ingested"]
                recorded, published = await self._deliver_pending((chat,), context)
                totals["memory_recorded"] += recorded
                totals["urgent_published"] += published
                totals["dropped_disallowed"] += batch_stats["dropped_disallowed"]

            retention_cutoff = self._now() - timedelta(
                hours=self._config.digest_retention_hours
            )
            self._store.prune_old_messages(int(retention_cutoff.timestamp() * 1000))

            result = cast(JsonObject, dict(totals))
            self._store.record_poll(
                polled_chats=totals["polled_chats"],
                ingested=totals["ingested"],
                urgent_published=totals["urgent_published"],
                memory_recorded=totals["memory_recorded"],
                dropped_disallowed=totals["dropped_disallowed"],
            )
            if poll_key is not None:
                self._store.save_receipt(poll_key, result)
            return result
        except ServiceError as exc:
            self._store.record_poll(
                polled_chats=0,
                ingested=0,
                urgent_published=0,
                memory_recorded=0,
                dropped_disallowed=0,
                error=exc.code,
            )
            raise
        finally:
            await self._notify_task("finish", context)

    def chat_digest(self, payload: JsonObject) -> JsonObject:
        chat_id, hours, limit = validate_digest_input(payload)
        runtime = self._sync_runtime()
        allowed_map = {chat.chat_id: chat for chat in runtime.allowed_chats}
        if chat_id is not None:
            if chat_id not in allowed_map:
                raise ServiceError(
                    "telegram_chat_not_allowed",
                    f"Чат {chat_id} не входит в allowed_chats",
                    {"chat_id": chat_id},
                )
            target_chats: tuple[AllowedChat, ...] = (allowed_map[chat_id],)
        else:
            target_chats = runtime.allowed_chats

        if not target_chats:
            return {
                "hours": hours,
                "chats": [],
                "messages": [],
                "total_messages": 0,
                "allowed_chat_count": 0,
            }

        cutoff_ms = int((self._now() - timedelta(hours=hours)).timestamp() * 1000)
        target_ids = [chat.chat_id for chat in target_chats]
        messages = self._store.query_digest(
            target_ids, min_occurred_at_ms=cutoff_ms, limit=limit
        )
        per_chat: dict[str, list[JsonObject]] = {
            chat.chat_id: [] for chat in target_chats
        }
        for msg in messages:
            cid = cast(str, msg["chat_id"])
            if cid in per_chat:
                per_chat[cid].append(msg)

        chat_summaries: list[JsonObject] = []
        for chat in target_chats:
            chat_msgs = per_chat[chat.chat_id]
            chat_summaries.append(
                {
                    "chat_id": chat.chat_id,
                    "title": chat.label,
                    "mode": chat.mode,
                    "message_count": len(chat_msgs),
                    "latest_occurred_at": (
                        chat_msgs[0]["occurred_at"] if chat_msgs else None
                    ),
                }
            )
        return {
            "hours": hours,
            "chats": cast(list[JsonValue], chat_summaries),
            "messages": cast(list[JsonValue], messages),
            "total_messages": len(messages),
            "allowed_chat_count": len(runtime.allowed_chats),
        }

    def search(self, payload: JsonObject) -> JsonObject:
        query, chat_id, limit = validate_search_input(payload)
        runtime = self._sync_runtime()
        allowed_map = {chat.chat_id: chat for chat in runtime.allowed_chats}
        if chat_id is not None:
            if chat_id not in allowed_map:
                raise ServiceError(
                    "telegram_chat_not_allowed",
                    f"Чат {chat_id} не входит в allowed_chats",
                    {"chat_id": chat_id},
                )
            target_ids = [chat_id]
        else:
            target_ids = [chat.chat_id for chat in runtime.allowed_chats]

        if not target_ids:
            return {"query": query, "messages": [], "total": 0}

        matches = self._store.search_messages(target_ids, query, limit=limit)
        return {
            "query": query,
            "messages": cast(list[JsonValue], matches),
            "total": len(matches),
        }

    def status(self, payload: JsonObject) -> JsonObject:
        validate_status_input(payload)
        runtime = self._sync_runtime()
        meta = self._store.get_status_meta()
        allowed_ids = [chat.chat_id for chat in runtime.allowed_chats]
        return {
            "read_only": True,
            "session_backend": runtime.session_backend,
            "session_name": runtime.session_name,
            "poll_interval_seconds": runtime.poll_interval_seconds,
            "allowed_chat_count": len(runtime.allowed_chats),
            "allowed_chats": [chat.to_json() for chat in runtime.allowed_chats],
            "mention_handles": list(runtime.mention_handles),
            "stored_digest_messages": self._store.count_messages(allowed_ids),
            "session_warning": DEDICATED_SESSION_WARNING,
            **meta,
        }

    def connection_status(self, payload: JsonObject) -> JsonObject:
        validate_status_input(payload)
        env_hash, _ = self._fallback_env_secrets()
        if self._connection_store is not None:
            return self._connection_store.public_status(fallback_api_hash=env_hash)
        runtime = self._sync_runtime()
        session_ready = (
            bool(runtime.session_string)
            if runtime.session_backend == "sqlite"
            else bool(runtime.backend_dsn)
        )
        return {
            "managed": False,
            "read_only": True,
            "configured": bool(runtime.api_id and runtime.api_hash and session_ready),
            "token_configured": runtime.token_configured,
            "api_hash_configured": runtime.api_hash is not None,
            "session_configured": session_ready,
            "api_id": runtime.api_id,
            "session_backend": runtime.session_backend,
            "session_name": runtime.session_name,
            "backend_dsn_configured": runtime.backend_dsn is not None,
            "poll_interval_seconds": runtime.poll_interval_seconds,
            "mention_handles": list(runtime.mention_handles),
            "allowed_chats": [chat.to_json() for chat in runtime.allowed_chats],
            "token_revision": "t1",
            "settings_revision": "s1",
            "credential_instance_id": CREDENTIAL_INSTANCE_ID,
            "credential_id": CREDENTIAL_ID,
            "session_warning": DEDICATED_SESSION_WARNING,
        }

    async def check_connection(self, payload: JsonObject) -> JsonObject:
        validate_status_input(payload)
        runtime = self._sync_runtime()
        result = await self._client.check_connection()
        return {
            **result,
            "read_only": True,
            "allowed_chat_count": len(runtime.allowed_chats),
            "session_warning": DEDICATED_SESSION_WARNING,
        }

    def update_settings(self, payload: JsonObject) -> JsonObject:
        if self._connection_store is None:
            raise ServiceError(
                "unsupported", "Динамическая настройка Telegram не включена", {}
            )
        receipt = self._connection_store.update_settings(payload)
        if self._on_config_changed is not None:
            self._on_config_changed()
        return receipt

    def lookup_settings_request(self, payload: JsonObject) -> JsonObject:
        request_id = validate_request_lookup_input(payload)
        if self._connection_store is None:
            return {"status": "not_recorded"}
        return self._connection_store.settings_request(request_id)

    def lookup_request(self, payload: JsonObject) -> JsonObject:
        request_id = validate_request_lookup_input(payload)
        poll_cached = self._store.lookup_receipt(f"poll:{request_id}")
        if poll_cached["found"]:
            return poll_cached
        return self._store.lookup_receipt(request_id)

from __future__ import annotations

import asyncio
import hashlib
import re
import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import AsyncIterator, cast
from urllib.parse import quote, urlsplit

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import ModelClient, load_ui_package
from serafima_plugin_sdk.action_gate import (
    ActionGateEngine,
    ActionGateStore,
    ActionSpec,
    CriticCallback,
    ModelCriticAndRewriter,
    RewriterCallback,
)
from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
from serafima_plugin_sdk.contracts.action_gate import (
    ActionDraft,
    ActionNotAppliedError,
    validate_operation,
)
from serafima_plugin_sdk.contracts.memory import MEMORY_RECALL_TAG_PREFIX
from serafima_plugin_sdk.sqlite_store import CommandReceiptStore, open_plugin_sqlite

from .application.snapshot import SnapshotService
from .config import GitLabConfig, parse_config
from .connection import ManagedConnection, ManagedConnectionStore, connection_directory
from .domain.ports import ReportStorageError, SnapshotError
from .infrastructure.http import GitLabHttp
from .infrastructure.reader import GitLabSnapshotReader
from .plugin import GitLabPlugin, _service_error, _url
from .watcher import Watcher
from .watch_reader import WatchReader

_ACTION_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_PROJECT_KEY_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,127}\Z")
_MR_PATH_RE = re.compile(r"/([^/]+)/-/merge_requests/(\d+)(?:/|\Z)")
_ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,15}-\d+)(?!-\d)\b")
_ALLOWED_MR_EMOJIS = frozenset({"thumbsup", "eyes", "white_check_mark"})
_EMOJI_LABELS = {
    "thumbsup": "Реакция thumbsup",
    "eyes": "Реакция eyes",
    "white_check_mark": "Реакция white_check_mark",
}


def _contains_recall_tag(*values: object) -> bool:
    for value in values:
        if isinstance(value, str) and MEMORY_RECALL_TAG_PREFIX in value.lower():
            return True
    return False


def _sanitize_memory_text(text: str, max_chars: int = 4000) -> str:
    cleaned = text.replace("\u2014", "-").replace("\u2013", "-").strip()
    return cleaned[:max_chars].strip()


def _project_key_from_mr_url(mr_url: str) -> str:
    path = urlsplit(mr_url).path.strip("/")
    if "/-/merge_requests/" in path:
        path = path.split("/-/merge_requests/", 1)[0]
    candidate = path.rsplit("/", 1)[-1] if path else ""
    if candidate and _PROJECT_KEY_RE.fullmatch(candidate):
        return candidate
    return "gitlab"


def _target_label_from_mr_url(mr_url: str, project_key: str) -> str:
    path = urlsplit(mr_url).path
    match = _MR_PATH_RE.search(path)
    if match is not None:
        return f"{match.group(1)} !{match.group(2)}"
    return f"{project_key} MR"


def _mr_iid_from_url(mr_url: str) -> str | None:
    match = _MR_PATH_RE.search(urlsplit(mr_url).path)
    return match.group(2) if match is not None else None


class _ActionReceiptStore:
    def __init__(self, state_dir: Path) -> None:
        self._db_path = Path(state_dir) / "gitlab_actions.sqlite3"
        self._conn: sqlite3.Connection | None = None
        self._ledger = CommandReceiptStore(
            table="mr_action_receipts",
            payload_column="receipt_json",
        )

    def open(self) -> sqlite3.Connection:
        if self._conn is None:
            conn = open_plugin_sqlite(self._db_path)
            self._ledger.ensure_schema(conn, clear_stale_pending=True)
            conn.commit()
            self._conn = conn
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def lookup(self, request_id: str) -> tuple[bool, str | None, JsonObject | None]:
        return self._ledger.lookup(self.open(), request_id)

    def check(
        self,
        request_id: str,
        fingerprint: str,
        *,
        conflict_message: str,
        in_progress_message: str = "Действие GitLab уже выполняется",
    ) -> JsonObject | None:
        return self._ledger.check(
            self.open(),
            request_id,
            fingerprint,
            conflict_message=conflict_message,
            in_progress_message=in_progress_message,
        )

    def reserve(
        self,
        request_id: str,
        fingerprint: str,
        *,
        conflict_message: str,
        in_progress_message: str = "Действие GitLab уже выполняется",
    ) -> JsonObject | None:
        return self._ledger.reserve(
            self.open(),
            request_id,
            fingerprint,
            conflict_message=conflict_message,
            in_progress_message=in_progress_message,
        )

    def finalize(self, request_id: str, fingerprint: str, receipt: JsonObject) -> None:
        self._ledger.finalize(self.open(), request_id, fingerprint, receipt)

    def clear(self, request_id: str, fingerprint: str) -> None:
        self._ledger.clear_pending(self.open(), request_id, fingerprint)


def _empty(payload: JsonObject) -> None:
    if not isinstance(payload, dict) or payload:
        raise ServiceError("bad_request", "Ожидается пустой объект", {})


def _one(payload: JsonObject, key: str) -> object:
    if not isinstance(payload, dict) or set(payload) != {key}:
        raise ServiceError("bad_request", "Некорректные данные запроса", {})
    return payload[key]


class ManagedGitLabPlugin(GitLabPlugin):
    def __init__(
        self, config: GitLabConfig, store: ManagedConnectionStore, env: PluginEnv
    ) -> None:
        self._config = config
        self._store = store
        self._env = env
        self.contributions = load_ui_package(
            "serafima_gitlab", "resources/cabinet.toml", owner=env.artifact
        )
        self._watcher = Watcher(self)
        self.provides = {
            "gitlab.watch.status.v0": self.watch_status,
            "gitlab.watch.configure.v0": self.watch_configure,
            "gitlab.watch.confirm.v0": self.watch_confirm,
            "gitlab.watch.requests.read.v0": self.watch_request,
            "gitlab.inbox.read.v0": self.inbox_read,
            "gitlab.inbox.report.read.v0": self.inbox_report,
            "gitlab.mr.recheck.v0": self.recheck,
            "gitlab.mr.recheck.requests.read.v0": self.recheck_request,
            "gitlab.mr.recheck.status.v0": self.recheck_status,
            "gitlab.mr.report.read.v0": self.review_report,
            "gitlab.mr.reviews.read.v0": self.manual_reviews,
            "gitlab.connection.check.v0": self.check_connection,
            "gitlab.connection.status.v0": self.connection_status,
            "gitlab.connection.requests.read.v0": self.connection_request,
            "gitlab.settings.read.v0": self.settings_read,
            "gitlab.settings.set_review_deadline.v0": self.settings_set,
            "gitlab.settings.requests.read.v0": self.settings_request,
            "gitlab.settings.history.v0": self.settings_history,
            "gitlab.mr.snapshot.v0": self.snapshot,
            "gitlab.mr.review.v0": self.review,
            "tools.list.v1": self.list,
            "tools.call.v1": self.call,
        }

    async def open(self) -> None:
        self._watcher.open()

    async def run(self) -> None:
        await self._watcher.run()

    async def close(self) -> None:
        await self._watcher.close()

    @asynccontextmanager
    async def _operation(
        self,
        selected: ManagedConnection | None = None,
    ) -> AsyncIterator[tuple[GitLabConfig, GitLabSnapshotReader]]:
        selected = selected or self._store.snapshot()
        if selected is None:
            raise _service_error(SnapshotError("not_configured"))
        config = replace(
            self._config,
            base_url=selected.base_url,
            review_deadline_seconds=selected.review_deadline_seconds,
        )
        reader = GitLabSnapshotReader(
            config, self._env.state_dir, http=GitLabHttp(config, token=selected.token)
        )
        try:
            yield config, reader
        finally:
            await reader.close()

    async def check_connection(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        _empty(payload)
        try:
            selected = self._store.snapshot()
            async with self._operation(selected) as (config, reader):
                async with asyncio.timeout(config.review_deadline_seconds):
                    result = await reader.check_connection()
                    account = WatchReader.checked_account(result)
                    if selected is not None:
                        try:
                            with self._store.fence(selected.resource_revision):
                                self._watcher.rechecks.store.checked(
                                    selected.resource_revision,
                                    account,
                                )
                        except ServiceError as exc:
                            if exc.code not in {
                                "connection_changed",
                                "gitlab_storage_error",
                                "unavailable",
                            }:
                                raise
                    return result
        except TimeoutError as exc:
            raise _service_error(SnapshotError("gitlab_timeout")) from exc
        except SnapshotError as exc:
            raise _service_error(exc) from exc

    async def snapshot(self, payload: JsonObject, context: CallContext) -> JsonObject:
        url = _url(payload)
        try:
            async with self._operation() as (config, reader):
                return await SnapshotService(
                    reader, config.review_deadline_seconds
                ).collect(url)
        except SnapshotError as exc:
            raise _service_error(exc) from exc

    async def review(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            return await self._watcher.manual_review(_url(payload), context)
        except TimeoutError as exc:
            raise _service_error(SnapshotError("gitlab_timeout")) from exc
        except SnapshotError as exc:
            raise _service_error(exc) from exc
        except ReportStorageError as exc:
            raise ServiceError(
                "gitlab_storage_error", "Не удалось прочитать сохранённый отчёт", {}
            ) from exc

    async def watch_status(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        _empty(payload)
        status = self._watcher.store.status()
        if status["awaiting_confirmation"] and not self._watcher.can_confirm():
            status["awaiting_confirmation"] = []
        return status

    async def watch_configure(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            return await self._watcher.configure(payload)
        except TimeoutError as exc:
            raise _service_error(SnapshotError("gitlab_timeout")) from exc
        except SnapshotError as exc:
            raise _service_error(exc) from exc

    async def watch_confirm(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        receipt = self._watcher.store.confirm(
            payload, active=self._watcher.can_confirm()
        )
        self._watcher.wake.set()
        return receipt

    async def watch_request(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return self._watcher.store.request(_one(payload, "request_id"))

    async def inbox_read(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return self._watcher.store.inbox(
            payload,
            items=self._watcher.rechecks.inbox_items(),
            revision_delta=self._watcher.rechecks.projection_revision(),
        )

    async def recheck(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            return await self._watcher.rechecks.admit(payload)
        except TimeoutError as exc:
            raise _service_error(SnapshotError("gitlab_timeout")) from exc
        except SnapshotError as exc:
            raise _service_error(exc) from exc
        except ReportStorageError as exc:
            raise ServiceError(
                "gitlab_storage_error", "Не удалось подтвердить сохранённый отчёт", {}
            ) from exc

    async def recheck_request(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return self._watcher.rechecks.store.request(_one(payload, "request_id"))

    async def recheck_status(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            return self._watcher.rechecks.status(payload)
        except (ReportStorageError, ValueError) as exc:
            raise ServiceError(
                "gitlab_storage_error", "Не удалось подтвердить сохранённый отчёт", {}
            ) from exc

    async def review_report(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            return self._watcher.rechecks.report(payload)
        except (ReportStorageError, ValueError) as exc:
            raise ServiceError(
                "gitlab_storage_error", "Не удалось подтвердить сохранённый отчёт", {}
            ) from exc

    async def manual_reviews(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            return self._watcher.rechecks.manual_reviews(payload)
        except (ReportStorageError, ValueError) as exc:
            raise ServiceError(
                "gitlab_storage_error", "Не удалось подтвердить сохранённый отчёт", {}
            ) from exc

    async def inbox_report(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            return self._watcher.read_report(payload)
        except ReportStorageError as exc:
            raise ServiceError(
                "gitlab_storage_error", "Не удалось прочитать сохранённый отчёт", {}
            ) from exc

    async def connection_status(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        _empty(payload)
        return self._store.status()

    async def connection_request(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return self._store.connection_request(_one(payload, "request_id"))

    async def settings_read(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        _empty(payload)
        return self._store.settings()

    async def settings_set(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return self._store.set_review_deadline(payload)

    async def settings_request(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return self._store.settings_request(_one(payload, "request_id"))

    async def settings_history(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return self._store.settings_history(_one(payload, "limit"))


def _parse_managed_config(
    config: JsonObject,
) -> tuple[GitLabConfig, ManagedConnectionStore]:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    fields = set(GitLabConfig.__dataclass_fields__) - {
        "base_url",
        "credential_env",
        "credential_file",
    }
    if (
        set(config) - fields - {"connection_dir_env"}
        or "connection_dir_env" not in config
    ):
        raise ConfigError("Некорректные поля config управляемого GitLab")
    directory = connection_directory(config["connection_dir_env"])
    parsed = parse_config(
        {
            "base_url": "https://gitlab.invalid",
            "credential_env": "SERAFIMA_MANAGED_GITLAB_UNUSED",
            **{
                key: value
                for key, value in config.items()
                if key != "connection_dir_env"
            },
        }
    )
    return parsed, ManagedConnectionStore(directory)


class _PluginContextResolver:
    def __init__(self, env: PluginEnv) -> None:
        self._env = env

    async def resolve(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await self._env.call("company_context", payload, context)


class _PluginIssueContext:
    def __init__(self, env: PluginEnv) -> None:
        self._env = env

    async def resolve_issues(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await self._env.call("issue_context", payload, context)


class AssistantGitLabPlugin(ManagedGitLabPlugin):
    requires = {
        **ManagedGitLabPlugin.requires,
        "company_context": "context.resolve.v1",
        "suggestions_publish": "suggestions.publish.v1",
        "suggestions_task": "suggestions.task.v1",
        "suggestions_reconcile": "suggestions.reconcile_source.v1",
    }

    def __init__(
        self, config: GitLabConfig, store: ManagedConnectionStore, env: PluginEnv
    ) -> None:
        super().__init__(config, store, env)
        self._action_receipts = _ActionReceiptStore(env.state_dir)
        self._action_gate_store = ActionGateStore(
            env.state_dir / "gitlab_action_gate.sqlite3"
        )
        self._action_gate_critic: CriticCallback | None = None
        self._action_gate_rewriter: RewriterCallback | None = None
        self._action_gate_now: Callable[[], datetime] | None = None
        self._memory_ledger_override: MemoryLedgerClient | None = None
        self.contributions = self.contributions + load_ui_package(
            "serafima_gitlab", "resources/assistant_actions.toml", owner=env.artifact
        )
        self.provides = {
            **self.provides,
            "gitlab.mr.comment.v1": self.mr_comment,
            "gitlab.mr.react.v1": self.mr_react,
            "gitlab.mr.action.request.v1": self.mr_action_request,
        }

    async def open(self) -> None:
        await super().open()
        self._action_receipts.open()
        self._action_gate_store.open()

    async def close(self) -> None:
        try:
            await super().close()
        finally:
            self._action_receipts.close()
            self._action_gate_store.close()

    def _context_resolver(self) -> _PluginContextResolver:
        return _PluginContextResolver(self._env)

    def _memory_ledger(self) -> MemoryLedgerClient | None:
        if self._memory_ledger_override is not None:
            return self._memory_ledger_override
        if "memory_append" not in self.requires:
            return None
        if not callable(getattr(self._env, "call", None)):
            return None

        async def call_append(
            payload: JsonObject, context: CallContext | None
        ) -> JsonObject:
            return await self._env.call("memory_append", payload, context)

        return MemoryLedgerClient(append=call_append)

    def _action_gate(self) -> ActionGateEngine:
        has_env_call = callable(getattr(self._env, "call", None))
        resolver = self._context_resolver() if has_env_call else None
        critic = self._action_gate_critic
        rewriter = self._action_gate_rewriter
        if has_env_call and (critic is None or rewriter is None):

            async def call_model(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await self._env.call("review_model", payload, context)

            model_helper = ModelCriticAndRewriter(
                ModelClient(call_model),
                max_output_tokens=min(self._config.max_output_tokens, 1024),
                max_body_chars=2000,
            )
            if critic is None:
                critic = model_helper.critique
            if rewriter is None:
                rewriter = model_helper.rewrite

        return ActionGateEngine(
            self._action_gate_store,
            self._config.action_gate,
            receipt_store=self._action_receipts,
            context_resolver=resolver,
            critic=critic,
            rewriter=rewriter,
            now_fn=self._action_gate_now,
        )

    async def _suggestions_publish(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._env.call("suggestions_publish", payload, context)

    async def _suggestions_task(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._env.call("suggestions_task", payload, context)

    async def _suggestions_reconcile(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._env.call("suggestions_reconcile", payload, context)

    async def _record_action_memory(
        self,
        *,
        request_id: str,
        response: JsonObject,
        context: CallContext | None,
    ) -> None:
        ledger = self._memory_ledger()
        if ledger is None or not response.get("executed"):
            return
        draft = cast(JsonObject | None, response.get("draft"))
        receipt = cast(JsonObject | None, response.get("receipt"))
        if not isinstance(draft, dict) or not isinstance(receipt, dict):
            return
        action_kind = str(draft.get("action_kind") or "mr_action")
        project_key = str(draft.get("project_key") or "gitlab")
        target = str(draft.get("target") or "")
        target_label = str(draft.get("target_label") or project_key)
        content_hash = str(draft.get("content_hash") or "")
        policy_mode = str(response.get("policy_mode") or "confirm")
        raw_preview = str(draft.get("preview_text") or "")
        if _contains_recall_tag(raw_preview, target):
            return
        preview_text = _sanitize_memory_text(raw_preview, 2000)
        if not preview_text or not target:
            return

        entity_refs: list[JsonObject] = [
            {"type": "project", "id": project_key, "raw": project_key}
        ]
        mr_iid = _mr_iid_from_url(target)
        if mr_iid is not None:
            entity_refs.append(
                {
                    "type": "mr",
                    "id": f"{project_key}!{mr_iid}",
                    "raw": f"!{mr_iid}",
                }
            )
        for match in _ISSUE_KEY_RE.finditer(preview_text):
            key = match.group(1)
            if len(entity_refs) < 8:
                entity_refs.append({"type": "issue", "id": key, "raw": key})

        ext_obj_id = receipt.get("note_id") or receipt.get("award_id") or request_id
        human_confirmed = (
            policy_mode == "confirm" or draft.get("preview_token") is not None
        )
        trust_tier = "user_explicit" if human_confirmed else "system_of_record"
        content_role = "human_user" if human_confirmed else "system_bot"
        idem = hashlib.sha256(
            f"gitlab:action:{action_kind}:{request_id}:{content_hash}".encode("utf-8")
        ).hexdigest()
        body = _sanitize_memory_text(
            f"GitLab {action_kind} ({target_label}): {preview_text}", 2400
        )
        try:
            await ledger.append(
                {
                    "unit_type": "observation",
                    "trust_tier": trust_tier,
                    "content_role": content_role,
                    "source_system": "gitlab",
                    "source_uri": target,
                    "external_id": f"gitlab:{action_kind}:{ext_obj_id}",
                    "idempotency_key": idem,
                    "entity_refs": entity_refs,
                    "provenance": {
                        "source": "gitlab",
                        "kind": "action_write",
                        "action_kind": action_kind,
                        "project_key": project_key,
                        "policy_mode": policy_mode,
                        "request_id": request_id,
                        "content_hash": content_hash,
                        "scope": f"project:{project_key}",
                    },
                    "body_raw": body,
                },
                context,
            )
        except Exception:
            pass

    async def _record_review_memory(
        self,
        *,
        mr_url: str,
        project_key: str,
        project_id: int,
        mr_iid: int,
        report: JsonObject,
        status: str,
        context: CallContext | None,
    ) -> None:
        ledger = self._memory_ledger()
        if ledger is None or status not in {"reviewed", "partial"}:
            return
        raw_title = str(report.get("title") or f"MR !{mr_iid}")
        raw_assessment = str(report.get("assessment") or "Разбор MR завершён.")
        findings = cast(list[dict], report.get("findings") or [])
        if _contains_recall_tag(
            raw_title,
            raw_assessment,
            mr_url,
            *(
                finding.get("title")
                for finding in findings[:5]
                if isinstance(finding, dict)
            ),
        ):
            return
        title = _sanitize_memory_text(raw_title, 200)
        assessment = _sanitize_memory_text(raw_assessment, 500)
        lines = [f"GitLab MR {project_key} !{mr_iid} ({title}): {assessment}"]
        for finding in findings[:5]:
            if isinstance(finding, dict):
                sev = str(finding.get("severity") or "")
                ftitle = _sanitize_memory_text(str(finding.get("title") or ""), 160)
                if ftitle:
                    lines.append(f"- [{sev}] {ftitle}" if sev else f"- {ftitle}")
        body = _sanitize_memory_text("\n".join(lines), 3000)
        if not body:
            return

        entity_refs: list[JsonObject] = [
            {"type": "project", "id": project_key, "raw": project_key},
            {"type": "mr", "id": f"{project_key}!{mr_iid}", "raw": f"!{mr_iid}"},
        ]
        raw_linked = report.get("linked_issues")
        if isinstance(raw_linked, list):
            for entry in raw_linked:
                if not isinstance(entry, dict):
                    continue
                issue_key = entry.get("issue_key") or entry.get("key")
                if isinstance(issue_key, str) and issue_key.strip():
                    entity_refs.append(
                        {
                            "type": "issue",
                            "id": issue_key.strip(),
                            "raw": issue_key.strip(),
                        }
                    )

        report_id = str(report.get("report_id") or "")
        rev = cast(dict, report.get("revision") or {})
        head_sha = str(rev.get("head_sha") or "")[:12]
        idem_seed = report_id or f"{project_id}:{mr_iid}:{head_sha}:{status}"
        idem = hashlib.sha256(f"gitlab:review:{idem_seed}".encode("utf-8")).hexdigest()
        try:
            await ledger.append(
                {
                    "unit_type": "observation",
                    "trust_tier": "system_of_record",
                    "content_role": "artifact",
                    "source_system": "gitlab",
                    "source_uri": mr_url,
                    "external_id": f"gitlab:review:{project_id}:{mr_iid}:{head_sha or 'rev'}",
                    "idempotency_key": idem,
                    "supersedes_key": f"gitlab:review:{project_id}:{mr_iid}",
                    "entity_refs": entity_refs,
                    "provenance": {
                        "source": "gitlab",
                        "kind": "mr_review",
                        "project_key": project_key,
                        "project_id": project_id,
                        "mr_iid": mr_iid,
                        "status": status,
                        "findings_count": len(findings),
                        "scope": f"project:{project_key}",
                    },
                    "body_raw": body,
                },
                context,
            )
        except Exception:
            pass

    def _validate_mr_action_envelope(
        self, payload: JsonObject, allowed_keys: set[str]
    ) -> tuple[str, str, str, str]:
        if not isinstance(payload, dict) or set(payload) - allowed_keys:
            raise ServiceError("bad_request", "Некорректные данные действия GitLab", {})
        request_id = payload.get("request_id")
        if (
            not isinstance(request_id, str)
            or _ACTION_ID_RE.fullmatch(request_id) is None
        ):
            raise ServiceError(
                "bad_request", "request_id обязателен для действия GitLab", {}
            )
        mr_url = payload.get("mr_url")
        if not isinstance(mr_url, str) or not mr_url.strip() or len(mr_url) > 2048:
            raise ServiceError(
                "bad_request", "mr_url должен быть корректной ссылкой", {}
            )
        clean_url = mr_url.strip()
        try:
            operation = validate_operation(payload.get("operation"))
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        raw_project_key = payload.get("project_key")
        if raw_project_key is not None:
            if (
                not isinstance(raw_project_key, str)
                or _PROJECT_KEY_RE.fullmatch(raw_project_key.strip()) is None
            ):
                raise ServiceError("bad_request", "Некорректный project_key", {})
            project_key = raw_project_key.strip()
        else:
            project_key = _project_key_from_mr_url(clean_url)
        return request_id, clean_url, operation, project_key

    async def _post_mr_action(
        self,
        *,
        mr_url: str,
        route_suffix: str,
        post_body: dict[str, object],
        build_receipt: dict[str, object],
        id_field: str,
    ) -> JsonObject:
        try:
            async with self._operation() as (_, reader):
                project_path, mr_iid = reader._mr_identity(mr_url)
                route = f"/projects/{quote(project_path, safe='')}/merge_requests/{mr_iid}/{route_suffix}"
                posted = await reader.http.post_json(route, post_body)
        except SnapshotError as exc:
            error = _service_error(exc)
            if exc.code in {
                "unauthorized",
                "access_denied",
                "not_found",
                "rate_limited",
                "not_configured",
                "invalid_credential",
                "credential_unavailable",
            }:
                raise ActionNotAppliedError(
                    error.code, error.message, error.details
                ) from exc
            raise error from exc
        return {
            **cast(JsonObject, build_receipt),
            id_field: posted.get("id"),
        }

    async def mr_comment(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        request_id, mr_url, operation, project_key = self._validate_mr_action_envelope(
            payload,
            {
                "request_id",
                "mr_url",
                "body",
                "operation",
                "preview_token",
                "content_hash",
                "rewrite_instruction",
                "project_key",
                "confirmed",
            },
        )
        gate = self._action_gate()
        target_label = _target_label_from_mr_url(mr_url, project_key)

        if operation == "cancel":
            return gate.cancel(
                preview_token=payload.get("preview_token"),
                source_kind="gitlab",
                action_kind="mr_comment",
                target=mr_url,
            )

        if operation == "rewrite":
            return await gate.rewrite(
                preview_token=payload.get("preview_token"),
                rewrite_instruction=payload.get("rewrite_instruction"),
                source_kind="gitlab",
                action_kind="mr_comment",
                target=mr_url,
                context=context,
            )

        raw_body = payload.get("body")
        clean_body: str | None = None
        if raw_body is not None:
            if (
                not isinstance(raw_body, str)
                or not raw_body.strip()
                or len(raw_body.strip()) > 2000
            ):
                raise ServiceError(
                    "bad_request", "Текст комментария должен быть 1..2000 символов", {}
                )
            clean_body = raw_body.strip()

        async def _execute_comment(draft: ActionDraft) -> JsonObject:
            body_text = str(draft.payload["body"])
            return await self._post_mr_action(
                mr_url=mr_url,
                route_suffix="notes",
                post_body={"body": body_text},
                build_receipt={"status": "ok", "mr_url": mr_url},
                id_field="note_id",
            )

        if operation == "preview":
            if clean_body is None:
                raise ServiceError(
                    "bad_request", "Текст комментария должен быть 1..2000 символов", {}
                )
            spec = ActionSpec(
                source_kind="gitlab",
                action_kind="mr_comment",
                project_key=project_key,
                target=mr_url,
                target_label=target_label,
                action_label="Комментарий в MR GitLab",
                preview_text=clean_body,
                payload={"body": clean_body},
            )
            response = await gate.preview(
                request_id=request_id,
                spec=spec,
                executor=_execute_comment,
                context=context,
                conflict_message="request_id уже использован с другим текстом",
                in_progress_message="Действие GitLab уже выполняется",
            )
            if response.get("executed"):
                await self._record_action_memory(
                    request_id=request_id, response=response, context=context
                )
            return response

        submitted_payload: JsonObject | None = (
            {"body": clean_body} if clean_body is not None else None
        )
        direct_spec = (
            ActionSpec(
                source_kind="gitlab",
                action_kind="mr_comment",
                project_key=project_key,
                target=mr_url,
                target_label=target_label,
                action_label="Комментарий в MR GitLab",
                preview_text=clean_body,
                payload={"body": clean_body},
            )
            if clean_body is not None
            else None
        )
        response = await gate.confirm(
            request_id=request_id,
            source_kind="gitlab",
            action_kind="mr_comment",
            project_key=project_key,
            target=mr_url,
            preview_token=payload.get("preview_token"),
            content_hash=payload.get("content_hash"),
            submitted_payload=submitted_payload,
            direct_spec=direct_spec,
            executor=_execute_comment,
            conflict_message="request_id уже использован с другим текстом",
            in_progress_message="Действие GitLab уже выполняется",
        )
        if response.get("executed"):
            await self._record_action_memory(
                request_id=request_id, response=response, context=context
            )
        return response

    async def mr_react(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        request_id, mr_url, operation, project_key = self._validate_mr_action_envelope(
            payload,
            {
                "request_id",
                "mr_url",
                "emoji",
                "operation",
                "preview_token",
                "content_hash",
                "rewrite_instruction",
                "project_key",
                "confirmed",
            },
        )
        gate = self._action_gate()
        target_label = _target_label_from_mr_url(mr_url, project_key)

        if operation == "cancel":
            return gate.cancel(
                preview_token=payload.get("preview_token"),
                source_kind="gitlab",
                action_kind="mr_react",
                target=mr_url,
            )

        if operation == "rewrite":
            raise ServiceError(
                "bad_request",
                "Переписывание не поддерживается для реакции MR",
                {},
            )

        raw_emoji = payload.get("emoji")
        clean_emoji: str | None = None
        if raw_emoji is not None:
            if not isinstance(raw_emoji, str) or raw_emoji not in _ALLOWED_MR_EMOJIS:
                raise ServiceError("bad_request", "Неподдерживаемая реакция emoji", {})
            clean_emoji = raw_emoji

        async def _execute_react(draft: ActionDraft) -> JsonObject:
            emoji_name = str(draft.payload["emoji"])
            return await self._post_mr_action(
                mr_url=mr_url,
                route_suffix="award_emoji",
                post_body={"name": emoji_name},
                build_receipt={"status": "ok", "mr_url": mr_url, "emoji": emoji_name},
                id_field="award_id",
            )

        if operation == "preview":
            if clean_emoji is None:
                raise ServiceError("bad_request", "Неподдерживаемая реакция emoji", {})
            spec = ActionSpec(
                source_kind="gitlab",
                action_kind="mr_react",
                project_key=project_key,
                target=mr_url,
                target_label=target_label,
                action_label="Реакция на MR GitLab",
                preview_text=_EMOJI_LABELS.get(clean_emoji, clean_emoji),
                payload={"emoji": clean_emoji},
            )
            response = await gate.preview(
                request_id=request_id,
                spec=spec,
                executor=_execute_react,
                context=context,
                conflict_message="request_id уже использован с другой реакцией",
                in_progress_message="Действие GitLab уже выполняется",
            )
            if response.get("executed"):
                await self._record_action_memory(
                    request_id=request_id, response=response, context=context
                )
            return response

        submitted_payload: JsonObject | None = (
            {"emoji": clean_emoji} if clean_emoji is not None else None
        )
        direct_spec = (
            ActionSpec(
                source_kind="gitlab",
                action_kind="mr_react",
                project_key=project_key,
                target=mr_url,
                target_label=target_label,
                action_label="Реакция на MR GitLab",
                preview_text=_EMOJI_LABELS.get(clean_emoji, clean_emoji),
                payload={"emoji": clean_emoji},
            )
            if clean_emoji is not None
            else None
        )
        response = await gate.confirm(
            request_id=request_id,
            source_kind="gitlab",
            action_kind="mr_react",
            project_key=project_key,
            target=mr_url,
            preview_token=payload.get("preview_token"),
            content_hash=payload.get("content_hash"),
            submitted_payload=submitted_payload,
            direct_spec=direct_spec,
            executor=_execute_react,
            conflict_message="request_id уже использован с другой реакцией",
            in_progress_message="Действие GitLab уже выполняется",
        )
        if response.get("executed"):
            await self._record_action_memory(
                request_id=request_id, response=response, context=context
            )
        return response

    async def mr_action_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        raw = _one(payload, "request_id")
        if not isinstance(raw, str) or _ACTION_ID_RE.fullmatch(raw) is None:
            raise ServiceError("bad_request", "Некорректный request_id", {})
        exists, _, receipt = self._action_receipts.lookup(raw)
        if not exists:
            self._action_gate_store.check_unconfirmed_dispatch(raw)
        if not exists or receipt is None:
            return {"found": False, "receipt": None}
        return {"found": True, "receipt": receipt}


class AssistantGitLabWithMemoryPlugin(AssistantGitLabPlugin):
    requires = {
        **AssistantGitLabPlugin.requires,
        "memory_append": "memory.ledger.append.v1",
    }


class AssistantGitLabWithJiraPlugin(AssistantGitLabPlugin):
    requires = {
        **AssistantGitLabPlugin.requires,
        "issue_context": "jira.issue.context.v1",
    }

    def _issue_context(self) -> _PluginIssueContext:
        return _PluginIssueContext(self._env)


class AssistantGitLabWithJiraAndMemoryPlugin(AssistantGitLabWithJiraPlugin):
    requires = {
        **AssistantGitLabWithJiraPlugin.requires,
        "memory_append": "memory.ledger.append.v1",
    }


def create_managed(config: JsonObject, env: PluginEnv) -> ManagedGitLabPlugin:
    parsed, store = _parse_managed_config(config)
    return ManagedGitLabPlugin(parsed, store, env)


def create_assistant(config: JsonObject, env: PluginEnv) -> AssistantGitLabPlugin:
    parsed, store = _parse_managed_config(config)
    return AssistantGitLabPlugin(parsed, store, env)


def create_assistant_with_memory(
    config: JsonObject, env: PluginEnv
) -> AssistantGitLabWithMemoryPlugin:
    parsed, store = _parse_managed_config(config)
    return AssistantGitLabWithMemoryPlugin(parsed, store, env)


def create_assistant_with_jira(
    config: JsonObject, env: PluginEnv
) -> AssistantGitLabWithJiraPlugin:
    parsed, store = _parse_managed_config(config)
    return AssistantGitLabWithJiraPlugin(parsed, store, env)


def create_assistant_with_jira_and_memory(
    config: JsonObject, env: PluginEnv
) -> AssistantGitLabWithJiraAndMemoryPlugin:
    parsed, store = _parse_managed_config(config)
    return AssistantGitLabWithJiraAndMemoryPlugin(parsed, store, env)

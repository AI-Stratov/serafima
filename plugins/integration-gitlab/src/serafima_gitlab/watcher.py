"""Structured managed GitLab polling and pinned, non-replayed review claims."""

from __future__ import annotations

import asyncio
import hashlib

import httpx
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import CallContext, JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import ModelClient

from .application.review import ReviewService
from .domain.models import Revision
from .domain.ports import ReportStorageError, SnapshotError
from .infrastructure.reports import ReportStore
from .rechecks import Rechecks
from .recheck_contracts import REASONS
from .watch_contracts import (
    WatchRelation,
    canonical_sha256,
    configure_input,
    bad,
    identifier,
    exact,
    project_ref,
    report_ref,
    revision,
    revision_value,
)
from .watch_reader import WatchReader
from .watch_publication import publish_review
from .watch_store import WatchStore

if TYPE_CHECKING:
    from .connection import ManagedConnection
    from .managed import ManagedGitLabPlugin

EXPECTED_SERVICES = {
    "connection_changed",
    "not_configured",
    "gitlab_timeout",
    "gitlab_storage_error",
    "analysis_unknown",
    "unavailable",
    "account_changed",
}
WATCH_ITEM_CAPACITY = "watch_item_capacity"


class FencedModel:
    def __init__(self, model: ModelClient, fence) -> None:
        self.model = model
        self.fence = fence

    async def complete(self, messages, tools, max_output_tokens, context=None):
        self.fence()
        result = await self.model.complete(messages, tools, max_output_tokens, context)
        self.fence()
        return result


class Watcher:
    def __init__(self, plugin: ManagedGitLabPlugin) -> None:
        self.plugin = plugin
        self.store: WatchStore = WatchStore(
            plugin._env.state_dir, plugin._env.instance_id
        )
        self.reports: ReportStore = ReportStore(plugin._env.state_dir)
        self.analysis_lock: asyncio.Lock = asyncio.Lock()
        self.stop: asyncio.Event = asyncio.Event()
        self.wake: asyncio.Event = asyncio.Event()
        self.tasks: list[asyncio.Task] = []
        self.finished = asyncio.Event()
        self.active_id: str | None = None
        self.checked: tuple[int, str, bool] | None = None
        self.rechecks = Rechecks(self)

    def open(self) -> None:
        self.store.open()
        self.rechecks.store.open()

    def _context_resolver(self):
        resolver = getattr(self.plugin, "_context_resolver", None)
        return resolver() if callable(resolver) else None

    def _issue_context(self):
        resolver = getattr(self.plugin, "_issue_context", None)
        return resolver() if callable(resolver) else None

    async def _notify_task(self, action: str, item: dict) -> None:
        task_fn = getattr(self.plugin, "_suggestions_task", None)
        if task_fn is None:
            return
        project_name = cast(str, item["project"]["path_with_namespace"]).rsplit("/", 1)[
            -1
        ]
        payload: JsonObject = (
            {
                "action": "start",
                "task_id": f"gitlab-{item['inbox_id']}",
                "source_kind": "gitlab",
                "label": f"Разбираю !{item['mr_iid']} в {project_name}",
            }
            if action == "start"
            else {"action": "finish", "task_id": f"gitlab-{item['inbox_id']}"}
        )
        try:
            await task_fn(payload, None)
        except Exception:
            pass

    async def _publish_suggestion(self, item: dict, report: dict, status: str) -> None:
        publish_fn = getattr(self.plugin, "_suggestions_publish", None)
        if publish_fn is None:
            return
        findings = cast(list[dict], report.get("findings", []))
        project_ns = cast(str, item["project"]["path_with_namespace"])
        project_key = project_ns.rsplit("/", 1)[-1]
        head_short = cast(str, item["revision"]["head_sha"])[:8]
        if not findings and status in {"reviewed", "partial"}:
            urgency = "silent_status"
            title = f"{project_key} !{item['mr_iid']}: можно не отвлекаться"
            why_now = "Критичных рисков не нашлось"
            summary = cast(
                str,
                report.get("assessment")
                or "Изменения проверены, критичных замечаний нет.",
            )[:500]
        elif any(f.get("severity") == "P1" for f in findings):
            urgency = "urgent"
            p1 = next((f for f in findings if f.get("severity") == "P1"), findings[0])
            p1_title = cast(str, p1.get("title") or "").strip()
            suffix = (
                p1_title if p1_title else f"критичный риск ({len(findings)} замечан.)"
            )
            title = f"{project_key} !{item['mr_iid']}: {suffix}"
            why_now = "Нужно внимание до мержа"
            assessment = cast(str, report.get("assessment") or "").strip()
            p1_expl = cast(str, p1.get("explanation") or "").strip()
            raw_summary = (
                p1_expl
                if p1_expl and p1_expl not in assessment
                else (assessment or p1_title or "Найден критичный риск в MR.")
            )
            summary = raw_summary[:500]
        else:
            urgency = "normal"
            title = (
                f"{project_key} !{item['mr_iid']}: есть {len(findings)} замечан."
                if findings
                else f"{project_key} !{item['mr_iid']}: требуется проверка"
            )
            why_now = f"Обновлён снимок {head_short}"
            summary = cast(str, report.get("assessment") or "Разбор MR завершён.")[:500]
        title = title[:80]
        evidence_links: list[dict] = [
            {"label": f"MR !{item['mr_iid']}", "url": item["mr_url"]}
        ]
        linked_keys: list[str] = []
        raw_linked = report.get("linked_issues")
        if isinstance(raw_linked, list):
            for entry in raw_linked:
                if not isinstance(entry, dict):
                    continue
                issue_key = entry.get("issue_key") or entry.get("key")
                if isinstance(issue_key, str) and issue_key:
                    linked_keys.append(issue_key)
                browse_url = entry.get("browse_url") or entry.get("url")
                if (
                    isinstance(issue_key, str)
                    and issue_key
                    and isinstance(browse_url, str)
                    and browse_url.startswith(("https://", "http://"))
                    and len(evidence_links) < 3
                ):
                    evidence_links.append(
                        {"label": f"Jira {issue_key}", "url": browse_url}
                    )
        if linked_keys:
            why_now = f"{why_now} · {', '.join(linked_keys[:2])}"[:160]
        payload: JsonObject = {
            "dedupe_key": f"gitlab:{item['project']['project_id']}:{item['mr_iid']}",
            "revision_key": cast(str, item["revision_sha256"]),
            "source_kind": "gitlab",
            "project_key": project_key,
            "urgency": urgency,
            "title": title,
            "summary": summary,
            "why_now": why_now,
            "evidence_links": evidence_links,
            "actions": [
                {
                    "kind": "open_url",
                    "label": "Открыть MR",
                    "url": item["mr_url"],
                }
            ],
        }
        try:
            await publish_fn(payload, None)
        except Exception:
            pass

    async def _record_review_memory(
        self,
        item: dict,
        report: dict,
        status: str,
        context: CallContext | None,
    ) -> None:
        record_fn = getattr(self.plugin, "_record_review_memory", None)
        if record_fn is None:
            return
        project_ns = cast(str, item["project"]["path_with_namespace"])
        project_key = project_ns.rsplit("/", 1)[-1]
        try:
            await record_fn(
                mr_url=cast(str, item["mr_url"]),
                project_key=project_key,
                project_id=int(item["project"]["project_id"]),
                mr_iid=int(item["mr_iid"]),
                report=cast(JsonObject, report),
                status=status,
                context=context,
            )
        except Exception:
            pass

    async def _record_manual_review_memory(
        self,
        project: JsonObject,
        pin: JsonObject,
        mr_url: str,
        report: JsonObject,
        context: CallContext | None,
    ) -> None:
        record_fn = getattr(self.plugin, "_record_review_memory", None)
        if record_fn is None:
            return
        project_ns = cast(str, project["path_with_namespace"])
        project_key = project_ns.rsplit("/", 1)[-1]
        try:
            await record_fn(
                mr_url=mr_url,
                project_key=project_key,
                project_id=int(cast(int, pin["project_id"])),
                mr_iid=int(cast(int, pin["mr_iid"])),
                report=report,
                status=str(report.get("status") or ""),
                context=context,
            )
        except Exception:
            pass

    async def _reconcile_suggestions(self, project: dict, rows: list[dict]) -> None:
        reconcile_fn = getattr(self.plugin, "_suggestions_reconcile", None)
        if reconcile_fn is None or len(rows) > 500:
            return
        project_id = project["project_id"]
        prefix = f"gitlab:{project_id}:"
        active_keys = [f"{prefix}{row['mr_iid']}" for row in rows]
        try:
            await reconcile_fn(
                {
                    "source_kind": "gitlab",
                    "dedupe_prefix": prefix,
                    "active_dedupe_keys": active_keys,
                    "state": "acted",
                },
                None,
            )
        except Exception:
            pass

    def _model(self, alias: str, fence):
        async def call(payload: JsonObject, context: CallContext | None) -> JsonObject:
            return await self.plugin._env.call(alias, payload, context)

        return FencedModel(ModelClient(call), fence)

    def fence(
        self,
        selected: ManagedConnection,
        policy_revision: int | None = None,
        item_id: str | None = None,
    ) -> None:
        with self.plugin._store.fence(selected.resource_revision):
            if policy_revision is not None:
                policy = self.store.policy()
                if (
                    not policy["enabled"]
                    or policy["revision"] != policy_revision
                    or item_id is not None
                    and not self.store.active(item_id, policy_revision)
                ):
                    raise SnapshotError("watch_changed")

    @staticmethod
    def _processing_enabled(policy: dict) -> bool:
        return policy["enabled"] and (
            policy["phase"] == "watching"
            or (policy["phase"], policy["reason_code"])
            == ("degraded", WATCH_ITEM_CAPACITY)
        )

    def can_confirm(self) -> bool:
        policy = self.store.policy()
        return self._processing_enabled(policy) and self.checked == (
            policy["revision"],
            self.plugin._store.status()["resource_revision"],
            True,
        )

    async def configure(self, payload: JsonObject) -> JsonObject:
        body = configure_input(payload)
        saved = self.store.saved(body)
        if saved is not None:
            return saved
        if (
            body["expected_resource_revision"]
            != self.store.status()["resource_revision"]
        ):
            raise ServiceError(
                "stale_revision",
                "Наблюдение уже изменилось",
                {"current_resource_revision": self.store.status()["resource_revision"]},
            )
        if not body["enabled"]:
            receipt = self.store.configure(body, None, None, None)
        else:
            selected = self.plugin._store.snapshot()
            if selected is None:
                raise ServiceError(
                    "not_configured", "Сначала сохраните подключение GitLab", {}
                )
            async with self.plugin._operation(selected) as (_, reader):
                async with asyncio.timeout(10):
                    discovery = WatchReader(reader)
                    projects: list[JsonObject] = []
                    seed = None
                    urls = (
                        cast(list[str], body["urls"])
                        if "urls" in body
                        else [cast(str, body["url"])]
                    )
                    for url in urls:
                        project, mr_iid = await discovery.configure(url)
                        if project in projects or (
                            "urls" in body and mr_iid is not None
                        ):
                            raise bad()
                        projects.append(project)
                        seed = mr_iid
                    account = await discovery.account()
            with self.plugin._store.fence(selected.resource_revision):
                receipt = self.store.configure(
                    body,
                    account,
                    next(iter(projects), None),
                    seed,
                    projects=projects,
                    instance_url=str(httpx.URL(selected.base_url)).rstrip("/"),
                )
        self.checked = None
        self.wake.set()
        return receipt

    async def run(self) -> None:
        if self.stop.is_set():
            self.finished.set()
            return
        self.open()
        try:
            async with asyncio.TaskGroup() as group:
                self.tasks = [
                    group.create_task(self._poll_loop()),
                    group.create_task(self._analysis_loop()),
                ]
        finally:
            try:
                if self.active_id is not None:
                    self.store.finish(self.active_id, "unknown", "interrupted")
                    self.active_id = None
                self.rechecks.store.interrupt()
            finally:
                self.finished.set()

    async def close(self) -> None:
        self.stop.set()
        self.wake.set()
        for task in self.tasks:
            task.cancel()
        results = await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.tasks:
            await self.finished.wait()
        self.tasks = []
        self.rechecks.store.interrupt()
        self.rechecks.store.close()
        self.store.close()
        for result in results:
            if isinstance(result, BaseException) and not isinstance(
                result, asyncio.CancelledError
            ):
                raise result

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.wake.wait(), seconds)
        except TimeoutError:
            pass
        self.wake.clear()

    async def _poll_loop(self) -> None:
        failures = 0
        while not self.stop.is_set():
            delay = 15.0
            began = asyncio.get_running_loop().time()
            try:
                await self.poll_once()
                failures = 0
                delay = max(0.0, 15.0 - (asyncio.get_running_loop().time() - began))
                policy = self.store.policy()
                if policy["enabled"] and policy["phase"] == "watching":
                    self.store.phase("watching", None, next_scan=self._next(delay))
            except TimeoutError:
                self.store.phase(
                    "degraded", "gitlab_timeout", next_scan=self._next(delay)
                )
            except SnapshotError as exc:
                failures += 1
                delay = (
                    min(300, 15 * 2 ** min(failures - 1, 5))
                    if exc.code == "rate_limited"
                    else 15
                )
                self.store.phase("degraded", exc.code, next_scan=self._next(delay))
            except ServiceError as exc:
                if exc.code not in {
                    "connection_changed",
                    "not_configured",
                    "unavailable",
                    "gitlab_storage_error",
                }:
                    raise
                self.store.phase("paused", exc.code, next_scan=self._next(delay))
            await self._wait(delay)

    @staticmethod
    def _next(seconds: float) -> str:
        return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()

    def _mark_item_capacity(self, policy: dict) -> None:
        if (policy["phase"], policy["reason_code"]) != (
            "degraded",
            WATCH_ITEM_CAPACITY,
        ):
            self.store.phase("degraded", WATCH_ITEM_CAPACITY)

    async def poll_once(self) -> None:
        policy = self.store.policy()
        if not policy["enabled"]:
            return
        self.rechecks.store.resource_revision()
        selected = self.plugin._store.snapshot()
        if selected is None:
            self.store.phase("paused", "not_configured")
            return
        if str(httpx.URL(selected.base_url)).rstrip("/") != policy["instance_url"]:
            self.store.phase("paused", "origin_changed")
            return
        check_key = (policy["revision"], selected.resource_revision)
        if (
            self.checked is not None
            and self.checked[:2] == check_key
            and not self.checked[2]
        ):
            self.store.phase("paused", "account_changed")
            return
        rows: list[dict] | None = None
        async with self.plugin._operation(selected) as (_, reader):
            async with asyncio.timeout(10):
                discovery = WatchReader(reader)
                if self.checked is None or self.checked[:2] != check_key:
                    account = await discovery.account()
                    matched = account["user_id"] == policy["account"]["user_id"]
                    self.checked = (*check_key, matched)
                    if not matched:
                        self.store.phase("paused", "account_changed")
                        return
                    self.rechecks.store.checked(selected.resource_revision, account)
                if not self.store.inbox_full():
                    rows = await discovery.list_scope(policy)
        with self.plugin._store.fence(selected.resource_revision):
            current = self.store.policy()
            if current["revision"] != policy["revision"]:
                return
            if rows is None or self.store.inbox_full():
                self._mark_item_capacity(current)
                return
            self.store.scan(rows)
            self.store.phase("watching", None, next_scan=self._next(15), scanned=True)
        # The complete union determines which Watch cards still belong in the feed.
        watched = {p["project_id"]: p for p in policy["projects"]}
        for row in [*policy["baseline"].values(), *rows]:
            if source := row.get("project"):
                watched[source["project_id"]] = source
        for project in watched.values():
            await self._reconcile_suggestions(
                project, [row for row in rows if row["project"] == project]
            )

    async def _analysis_loop(self) -> None:
        while not self.stop.is_set():
            wait = 1
            try:
                worked = await self.process_once()
            except (TimeoutError, SnapshotError) as exc:
                self.store.phase(
                    "degraded",
                    "gitlab_timeout" if isinstance(exc, TimeoutError) else exc.code,
                    next_scan=self._next(15),
                )
                worked = False
            except ServiceError as exc:
                if exc.code not in {
                    "connection_changed",
                    "not_configured",
                    "unavailable",
                    "gitlab_storage_error",
                }:
                    raise
                if exc.code == "gitlab_storage_error":
                    wait = 15
                    if self.store.policy()["enabled"]:
                        self.store.phase("paused", exc.code, next_scan=self._next(15))
                else:
                    self.store.phase("degraded", exc.code, next_scan=self._next(15))
                worked = False
            if not worked:
                await self._wait(wait)

    async def process_once(self) -> bool:
        async with self.analysis_lock:
            explicit = self.rechecks.store.claim()
            if explicit is not None:
                await self.rechecks.execute(explicit)
                return True
            policy = self.store.policy()
            inbox_full = self.store.inbox_full()
            if not self._processing_enabled(policy):
                return False
            selected = self.plugin._store.snapshot()
            if selected is None:
                raise ServiceError(
                    "not_configured", "Подключение GitLab не настроено", {}
                )
            if self.checked != (policy["revision"], selected.resource_revision, True):
                return False
            found = None if inbox_full else self.store.discovery()
            if found is not None:
                key, expected = found
                async with self.plugin._operation(selected) as (_, reader):
                    try:
                        async with asyncio.timeout(10):
                            full = await WatchReader(reader).resolve(
                                expected["project"], expected
                            )
                    except SnapshotError as exc:
                        if expected["mr_iid"] == policy["seed_mr_iid"] and exc.code in {
                            "not_found",
                            "identity_mismatch",
                        }:
                            raise SnapshotError("seed_unavailable") from exc
                        if exc.code in {
                            "revision_changed",
                            "not_found",
                            "identity_mismatch",
                        }:
                            self.store.discard(key)
                            return True
                        raise
                with self.plugin._store.fence(selected.resource_revision):
                    if self.store.policy()["revision"] != policy["revision"]:
                        return False
                    assignment = self.store.resolved(key, expected, full)
                if assignment is not None:
                    await self._notify_assignment(assignment)
            with self.plugin._store.fence(selected.resource_revision):
                current = self.store.policy()
                if current["revision"] != policy["revision"]:
                    return False
                if current["phase"] == "watching" and self.store.inbox_full():
                    self._mark_item_capacity(current)
                item = self.store.claim()
            if item is None:
                return found is not None
            self.active_id = item["inbox_id"]
            await self._notify_task("start", item)
            try:
                if item.get("relation") in {
                    WatchRelation.AUTHOR,
                    WatchRelation.ASSIGNED,
                }:
                    await self._verify_scope(item, selected, policy)
                report = await self._analyze_item(item, selected, policy["revision"])
                if policy["auto_publish"] and report["status"] == "reviewed":
                    async with self.plugin._operation(selected) as (_, reader):
                        await publish_review(
                            reader,
                            self.store,
                            item,
                            policy,
                            report,
                            lambda: self.fence(
                                selected, policy["revision"], item["inbox_id"]
                            ),
                        )
                with self.plugin._store.fence(selected.resource_revision):
                    if not self.store.active(item["inbox_id"], policy["revision"]):
                        raise SnapshotError("watch_changed")
                    self.rechecks.publish(
                        item["project"],
                        item["revision"],
                        policy["account"],
                        selected,
                        report,
                    )
                    ref = self._ref(item, report)
                    status = report["status"]
                    mapped = {
                        "reviewed": "reviewed",
                        "partial": "partial",
                        "stale": "stale",
                        "verification_unknown": "unknown",
                    }[status]
                    self.store.finish(
                        item["inbox_id"],
                        mapped,
                        (
                            next(
                                (
                                    code
                                    for code in report["verification_errors"]
                                    if code in REASONS
                                ),
                                "model_verification_unavailable",
                            )
                            if mapped == "unknown"
                            else None
                        ),
                        ref,
                    )
                await self._publish_suggestion(item, report, mapped)
                await self._record_review_memory(item, report, mapped, None)
            except asyncio.CancelledError:
                self.store.finish(item["inbox_id"], "unknown", "interrupted")
                raise
            except TimeoutError:
                self.store.finish(item["inbox_id"], "unknown", "gitlab_timeout")
            except SnapshotError as exc:
                self.store.finish(
                    item["inbox_id"],
                    (
                        "stale"
                        if exc.code == "revision_changed"
                        else "unknown" if exc.code == "watch_changed" else "failure"
                    ),
                    exc.code,
                )
            except ServiceError as exc:
                if exc.code not in EXPECTED_SERVICES:
                    raise
                self.store.finish(
                    item["inbox_id"],
                    (
                        "unknown"
                        if exc.code
                        in {"connection_changed", "analysis_unknown", "gitlab_timeout"}
                        else "failure"
                    ),
                    exc.code,
                )
            except ReportStorageError:
                self.store.finish(item["inbox_id"], "failure", "gitlab_storage_error")
            finally:
                try:
                    await asyncio.shield(self._notify_task("finish", item))
                except BaseException:
                    pass
                self.active_id = None
            return True

    async def _notify_assignment(self, item: dict) -> None:
        publish = getattr(self.plugin, "_suggestions_publish", None)
        if publish is None:
            return
        payload: JsonObject = {
            "dedupe_key": f"gitlab:{item['project']['project_id']}:{item['mr_iid']}",
            "revision_key": f"confirm-{item['revision_sha256']}",
            "source_kind": "gitlab",
            "project_key": str(item["project"]["path_with_namespace"])
            .split("/")[-1]
            .upper()[:64],
            "urgency": "normal",
            "title": f"Назначено ревью !{item['mr_iid']}"[:120],
            "summary": str(item["title"])[:500],
            "why_now": "Подтвердите проверку этой ревизии в настройках GitLab.",
            "evidence_links": [{"label": "Открыть MR", "url": item["mr_url"]}],
            "actions": [
                {"kind": "open_url", "label": "Открыть MR", "url": item["mr_url"]}
            ],
        }
        try:
            await publish(payload, None)
        except (ServiceError, OSError, TimeoutError):
            # The durable inbox still exposes the pending revision for confirmation.
            return

    async def _verify_scope(
        self, item: dict, selected: ManagedConnection, policy: dict
    ) -> None:
        async with self.plugin._operation(selected) as (_, reader):
            await WatchReader(reader).verify_target(item, policy)
        self.fence(selected, policy["revision"], item["inbox_id"])

    def _cached(
        self, project: JsonObject, pin: JsonObject, url: str, *, watch: bool = False
    ) -> dict | None:
        explicit = self.rechecks.cached(project, pin, url)
        if explicit is not None:
            return explicit
        previous = self.store.previous_attempt(project, pin)
        if previous is not None and previous["report_id"] is None:
            raise ServiceError(
                "analysis_unknown", "У прежней попытки нет подтверждённого отчёта", {}
            )
        if previous and previous["report_id"]:
            value, _ = self.reports.read_exact(
                previous["report_id"],
                identifier(pin["project_id"]),
                identifier(pin["mr_iid"]),
            )
            if revision(value["revision"]) == pin and value["web_url"] == url:
                self.rechecks.publication_current(
                    project, pin, value["report_id"], required=watch
                )
                if (
                    value["status"] == "reviewed"
                    and not value["coverage"]["reviewed_files"]
                ):
                    raise ServiceError(
                        "analysis_unknown",
                        "В сохранённом отчёте нет проверенных файлов",
                        {},
                    )
                return value
        latest = self.reports.latest(
            identifier(pin["project_id"]), identifier(pin["mr_iid"])
        )
        if (
            latest is not None
            and revision(latest["revision"]) == pin
            and latest["web_url"] == url
            and (latest["status"] != "reviewed" or latest["coverage"]["reviewed_files"])
        ):
            self.rechecks.publication_current(
                project, pin, latest["report_id"], required=watch
            )
            return latest
        if previous is not None:
            raise ServiceError(
                "analysis_unknown",
                "Эта ревизия уже запускалась без подтверждённого отчёта",
                {},
            )
        return None

    async def _analyze_item(
        self, item: dict, selected: ManagedConnection, policy_revision: int
    ) -> dict:
        async with self.plugin._operation(selected) as (config, reader):
            async with asyncio.timeout(config.review_deadline_seconds):
                self.fence(selected, policy_revision, item["inbox_id"])
                snapshot = await reader.collect(item["mr_url"])
                if revision_value(snapshot.revision) != item["revision"]:
                    raise SnapshotError("revision_changed")
                cached = self._cached(
                    item["project"], item["revision"], item["mr_url"], watch=True
                )
                if cached is not None:
                    if not snapshot.is_current or not await reader.is_current(snapshot):
                        raise SnapshotError("revision_changed")
                    return cached
                account = self.store.policy()["account"]
                self.rechecks.store.preflight_publication(
                    item["project"],
                    item["revision"],
                    account,
                    selected.resource_revision,
                )
                fence = lambda: self.fence(selected, policy_revision, item["inbox_id"])
                return await ReviewService(
                    reader,
                    self._model("analysis_model", fence),
                    self._model("review_model", fence),
                    self.reports,
                    config,
                    context_resolver=self._context_resolver(),
                    issue_context=self._issue_context(),
                ).analyze(
                    item["mr_url"],
                    None,
                    expected_revision=Revision(**item["revision"]),
                    snapshot=snapshot,
                )

    async def manual_review(self, url: str, context: CallContext) -> JsonObject:
        async with self.analysis_lock:
            selected = self.plugin._store.snapshot()
            if selected is None:
                raise ServiceError(
                    "not_configured", "Подключение GitLab не настроено", {}
                )
            async with self.plugin._operation(selected) as (config, reader):
                async with asyncio.timeout(config.review_deadline_seconds):
                    snapshot = await reader.collect(url)
                    path, _ = reader._mr_identity(url)
                    project = project_ref(
                        {
                            "instance_url": selected.base_url,
                            "project_id": snapshot.revision.project_id,
                            "path_with_namespace": path,
                        }
                    )
                    pin = revision_value(snapshot.revision)
                    cached = self._cached(project, pin, snapshot.web_url)
                    if cached is not None:
                        if not snapshot.is_current or not await reader.is_current(
                            snapshot
                        ):
                            raise SnapshotError("revision_changed")
                        return cast(JsonObject, cached)
                    account = await WatchReader(reader).account()
                    with self.plugin._store.fence(selected.resource_revision):
                        self.rechecks.store.preflight_publication(
                            project, pin, account, selected.resource_revision
                        )
                        self.store.begin_manual(project, pin)
                    report_id = None
                    try:
                        fence = lambda: self.fence(selected)
                        report = await ReviewService(
                            reader,
                            self._model("analysis_model", fence),
                            self._model("review_model", fence),
                            self.reports,
                            config,
                            context_resolver=self._context_resolver(),
                            issue_context=self._issue_context(),
                        ).analyze(
                            url,
                            context,
                            expected_revision=snapshot.revision,
                            snapshot=snapshot,
                        )
                        with self.plugin._store.fence(selected.resource_revision):
                            self.rechecks.publish(
                                project, pin, account, selected, report
                            )
                            report_id = cast(str, report["report_id"])
                        await self._record_manual_review_memory(
                            project, pin, snapshot.web_url, report, context
                        )
                        return report
                    finally:
                        self.store.finish_manual(project, pin, report_id)

    def _ref(self, item: dict, report: dict) -> JsonObject:
        value, raw = self.reports.read_exact(
            report["report_id"], item["revision"]["project_id"], item["mr_iid"]
        )
        if (
            revision(value["revision"]) != item["revision"]
            or value["web_url"] != item["mr_url"]
        ):
            raise ReportStorageError("report_subject_mismatch")
        return {
            "provider_instance_id": self.plugin._env.instance_id,
            "inbox_id": item["inbox_id"],
            "instance_url": item["project"]["instance_url"],
            "project_id": item["revision"]["project_id"],
            "mr_iid": item["mr_iid"],
            "revision_sha256": item["revision_sha256"],
            "report_id": value["report_id"],
            "report_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        }

    def read_report(self, payload: JsonObject) -> JsonObject:
        supplied = report_ref(exact(payload, {"ref"})["ref"])
        item = self.store.owned_report(supplied, items=self.rechecks.inbox_items())
        report, raw = self.reports.read_exact(
            cast(str, supplied["report_id"]),
            identifier(supplied["project_id"]),
            identifier(supplied["mr_iid"]),
        )
        if (
            revision(report["revision"]) != item["revision"]
            or report["web_url"] != item["mr_url"]
            or hashlib.sha256(raw.encode()).hexdigest() != supplied["report_sha256"]
            or canonical_sha256(item["revision"]) != supplied["revision_sha256"]
        ):
            raise ReportStorageError("report_subject_mismatch")
        return {
            "ref": supplied,
            "revision_json": canonical_json(item["revision"]),
            "report_json": raw,
        }

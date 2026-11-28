"""Explicit pinned rechecks and retained report reads owned by managed GitLab."""

from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import datetime
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json

from .application.review import ReviewService
from .domain.models import Revision
from .domain.ports import ReportStorageError, SnapshotError
from .recheck_contracts import REASONS, command_input, read_input
from .recheck_store import RecheckStore
from .watch_contracts import exact, identifier, project_ref, revision, revision_value
from .watch_reader import WatchReader

if TYPE_CHECKING:
    from .watcher import Watcher


def refused(code: str) -> ServiceError:
    return ServiceError(code, "Перепроверка этого отчёта сейчас недоступна", {})


class Rechecks:
    def __init__(self, watcher: Watcher) -> None:
        self.watcher = watcher
        self.store = RecheckStore(watcher.store)

    def _connection(self) -> dict:
        value = self.watcher.plugin._store.status()
        if not value["configured"] or value["instance_url"] is None:
            raise refused("not_configured")
        return value

    def _ref(self, report: dict, raw: str, origin: str) -> JsonObject:
        pin = revision(report["revision"])
        return {
            "provider_instance_id": self.watcher.plugin._env.instance_id,
            "instance_url": origin,
            "project_id": pin["project_id"],
            "mr_iid": pin["mr_iid"],
            "revision_sha256": hashlib.sha256(
                canonical_json(pin).encode("utf-8")
            ).hexdigest(),
            "report_id": report["report_id"],
            "report_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        }

    @staticmethod
    def _project(report: dict, origin: str, pin: JsonObject) -> JsonObject:
        url = report.get("web_url")
        prefix = origin.rstrip("/") + "/"
        suffix = f"/-/merge_requests/{pin['mr_iid']}"
        if (
            not isinstance(url, str)
            or not url.startswith(prefix)
            or not url.endswith(suffix)
        ):
            raise ReportStorageError("report_subject_mismatch")
        return project_ref(
            {
                "instance_url": origin,
                "project_id": pin["project_id"],
                "path_with_namespace": url[len(prefix) : -len(suffix)],
            }
        )

    def _record(
        self,
        identifier: str,
        origin: str | None,
        *,
        maximum: int = 8 * 1024 * 1024,
        claim_key: str | None = None,
        deadline: float | None = None,
    ) -> tuple[dict, str, JsonObject, JsonObject]:
        report, raw = self.watcher.reports.read_claimed(identifier, maximum=maximum)
        try:
            pin = revision(report.get("revision"))
            if report.get("status") not in {
                "reviewed",
                "partial",
                "stale",
                "verification_unknown",
            }:
                raise ReportStorageError("report_status_invalid")
            observed = report.get("observed_at")
            if (
                not isinstance(observed, str)
                or len(observed) > 64
                or datetime.fromisoformat(observed).tzinfo is None
            ):
                raise ReportStorageError("report_time_invalid")
            project = (
                self._project(report, origin, pin)
                if origin is not None
                else self._manual_project(report, pin, claim_key, deadline)
            )
        except (ServiceError, ValueError, TypeError) as exc:
            raise ReportStorageError("report_metadata_invalid") from exc
        return report, raw, project, pin

    def _manual_project(
        self,
        report: dict,
        pin: JsonObject,
        claim_key: str | None,
        deadline: float | None,
    ) -> JsonObject:
        url = report.get("web_url")
        if not isinstance(url, str) or len(url) > 8192 or claim_key is None:
            raise ReportStorageError("manual_claim_subject_mismatch")
        parsed = urlsplit(url)
        suffix = f"/-/merge_requests/{pin['mr_iid']}"
        if parsed.query or parsed.fragment or not parsed.path.endswith(suffix):
            raise ReportStorageError("manual_claim_subject_mismatch")
        parts = parsed.path[: -len(suffix)].removeprefix("/").split("/")
        matches = []
        for split in range(len(parts) - 1):
            if deadline is not None and time.monotonic() >= deadline:
                raise refused("unavailable")
            base_path = "/" + "/".join(parts[:split]) if split else ""
            origin = urlunsplit((parsed.scheme, parsed.netloc, base_path, "", ""))
            try:
                project = self._project(report, origin, pin)
            except ServiceError:
                continue
            if self.watcher.store.subject_key(project, pin) == claim_key:
                matches.append(project)
        if len(matches) != 1:
            raise ReportStorageError("manual_claim_subject_mismatch")
        return matches[0]

    def _owned(
        self,
        ref: JsonObject,
        raw_pin: str,
        pin: JsonObject,
        *,
        maximum: int = 8 * 1024 * 1024,
    ) -> tuple[dict, str, JsonObject]:
        connection = self._connection()
        if (
            ref["provider_instance_id"] != self.watcher.plugin._env.instance_id
            or ref["instance_url"] != connection["instance_url"]
        ):
            raise refused("not_found")
        manual = self.watcher.store.manual_claims()
        candidates = [
            key
            for key, row in manual.items()
            if isinstance(row, dict) and row.get("report_id") == ref["report_id"]
        ]
        observations = self.watcher.store.observations()
        inbox_owned = any(
            row["report_ref"] is not None
            and {key: row["report_ref"][key] for key in ref} == ref
            and row["revision"] == pin
            for row in observations.values()
        )
        chain_owned = self.store.owns(ref, pin)
        if not candidates and not inbox_owned and not chain_owned:
            raise refused("not_found")
        report, raw, project, actual = self._record(
            ref["report_id"], connection["instance_url"], maximum=maximum
        )
        if (
            actual != pin
            or canonical_json(actual) != raw_pin
            or self._ref(report, raw, connection["instance_url"]) != ref
            or candidates
            and self.watcher.store.subject_key(project, pin) not in candidates
        ):
            raise ReportStorageError("report_subject_mismatch")
        return report, raw, project

    def status(self, payload: JsonObject) -> JsonObject:
        ref, raw_pin, pin = read_input(payload)
        _, _, project = self._owned(ref, raw_pin, pin)
        return {
            "resource_revision": self.store.resource_revision(),
            "prior_report": ref,
            "revision_json": raw_pin,
            "attempt": self.store.public(self.store.head(project, pin)),
        }

    def report(self, payload: JsonObject) -> JsonObject:
        ref, raw_pin, pin = read_input(payload, "ref")
        _, raw, _ = self._owned(ref, raw_pin, pin)
        return {"ref": ref, "revision_json": raw_pin, "report_json": raw}

    def _latest(
        self, project: JsonObject, pin: JsonObject, ref: JsonObject
    ) -> dict | None:
        head = self.store.head(project, pin)
        if head is not None:
            if head["status"] in {"pending", "analyzing"}:
                raise refused("unavailable")
            expected = head["report_ref"] or head["request"]["prior_report"]
            if expected != ref:
                raise refused("stale_report")
        else:
            key = self.watcher.store.subject_key(project, pin)
            manual = self.watcher.store.manual_claims().get(key)
            observed = self.watcher.store.observations().get(key)
            accepted = set()
            if (
                manual is not None
                and manual["status"] == "done"
                and manual["report_id"] is not None
            ):
                accepted.add(manual["report_id"])
            if observed is not None and observed["report_ref"] is not None:
                accepted.add(observed["report_ref"]["report_id"])
            if accepted != {ref["report_id"]}:
                raise refused("stale_report")
        return head

    def publish(
        self,
        project: JsonObject,
        pin: JsonObject,
        account: JsonObject,
        selected,
        report: dict,
    ) -> None:
        value, raw = self.watcher.reports.read_exact(
            report["report_id"], pin["project_id"], pin["mr_iid"]
        )
        if (
            revision(value["revision"]) != pin
            or self._project(value, selected.base_url, pin) != project
        ):
            raise ReportStorageError("publication_subject_mismatch")
        self.store.publish(
            project,
            pin,
            account,
            selected.resource_revision,
            self._ref(value, raw, selected.base_url),
        )

    def publication_current(
        self,
        project: JsonObject,
        pin: JsonObject,
        report_id: str,
        *,
        required: bool = False,
    ) -> bool:
        published = self.store.publication(report_id)
        if published is None:
            if required:
                raise refused("analysis_unknown")
            return False
        current = self._connection()
        account = self.store.current_account(current["resource_revision"])
        if (
            published["project"] != project
            or published["revision"] != pin
            or published["project"]["instance_url"] != current["instance_url"]
            or published["connection_revision"] != current["resource_revision"]
            or account is None
            or account["user_id"] != published["account"]["user_id"]
        ):
            raise refused("analysis_unknown")
        return True

    async def admit(self, payload: JsonObject) -> JsonObject:
        body = command_input(payload)
        saved = self.store.saved(body)
        if saved is not None:
            return saved
        self.store.preflight(body)
        if self.watcher.analysis_lock.locked() or self.watcher.stop.is_set():
            raise refused("unavailable")
        async with self.watcher.analysis_lock:
            self.store.preflight(body)
            ref, raw_pin, pin = read_input(
                {key: body[key] for key in ("prior_report", "revision_json")}
            )
            prior, _, project = self._owned(ref, raw_pin, pin)
            head = self._latest(project, pin, ref)
            if prior["status"] != "verification_unknown" and not (
                head is not None
                and head["status"] == "unknown"
                and head["report_ref"] is None
            ):
                raise refused("not_eligible")
            selected = self.watcher.plugin._store.snapshot()
            if selected is None:
                raise refused("not_configured")
            if selected.base_url != project["instance_url"]:
                raise refused("origin_changed")
            async with self.watcher.plugin._operation(selected) as (_, reader):
                async with asyncio.timeout(10):
                    discovery = WatchReader(reader)
                    canonical, seed = await discovery.configure(prior["web_url"])
                    account = await discovery.account()
                    full = await discovery.resolve(
                        project,
                        {
                            "mr_iid": pin["mr_iid"],
                            "head_sha": pin["head_sha"],
                            "diff_refs": {
                                key: pin[key]
                                for key in ("base_sha", "start_sha", "head_sha")
                            },
                        },
                    )
            if canonical != project or seed != pin["mr_iid"] or full != pin:
                raise refused("revision_changed")
            if head is not None and head["account"]["user_id"] != account["user_id"]:
                raise refused("account_changed")
            publication = self.store.publication(ref["report_id"])
            if (
                publication is not None
                and publication["account"]["user_id"] != account["user_id"]
            ):
                raise refused("account_changed")
            with self.watcher.plugin._store.fence(selected.resource_revision):
                self._latest(project, pin, ref)
                receipt = self.store.admit(
                    body, project, pin, account, selected.resource_revision
                )
            self.watcher.wake.set()
            return receipt

    def _fence(self, row: dict, selected) -> None:
        with self.watcher.plugin._store.fence(selected.resource_revision):
            self._active(row, selected)

    def _active(self, row: dict, selected) -> None:
        head = self.store.head(row["project"], row["revision"])
        if (
            selected.resource_revision != row["connection_revision"]
            or head is None
            or head["attempt_id"] != row["attempt_id"]
            or head["status"] != "analyzing"
        ):
            raise SnapshotError("connection_changed")

    def _interrupt(self, key: str) -> None:
        try:
            self.store.finish(key, "unknown", "interrupted")
        except ServiceError as exc:
            if exc.code != "gitlab_storage_error":
                raise

    async def execute(self, row: dict) -> None:
        try:
            selected = self.watcher.plugin._store.snapshot()
            if selected is None:
                raise SnapshotError("not_configured")
            self._fence(row, selected)
            prior, _, _ = self._owned(
                row["request"]["prior_report"],
                row["request"]["revision_json"],
                row["revision"],
            )
            async with self.watcher.plugin._operation(selected) as (config, reader):
                async with asyncio.timeout(config.review_deadline_seconds):
                    snapshot = await reader.collect(prior["web_url"])
                    if revision_value(snapshot.revision) != row["revision"]:
                        raise SnapshotError("revision_changed")
                    fence = lambda: self._fence(row, selected)
                    report = await ReviewService(
                        reader,
                        self.watcher._model("analysis_model", fence),
                        self.watcher._model("review_model", fence),
                        self.watcher.reports,
                        config,
                        context_resolver=self.watcher._context_resolver(),
                        issue_context=self.watcher._issue_context(),
                    ).analyze(
                        prior["web_url"],
                        None,
                        expected_revision=Revision(**row["revision"]),
                        snapshot=snapshot,
                        previous_report=prior,
                    )
            with self.watcher.plugin._store.fence(selected.resource_revision):
                self._active(row, selected)
                checked, raw = self.watcher.reports.read_exact(
                    report["report_id"],
                    row["revision"]["project_id"],
                    row["revision"]["mr_iid"],
                )
                if (
                    checked["revision"] != row["revision"]
                    or checked["previous_report_id"] != prior["report_id"]
                ):
                    raise ReportStorageError("recheck_result_mismatch")
                status = (
                    "unknown"
                    if report["status"] == "verification_unknown"
                    else report["status"]
                )
                reason = (
                    next(
                        (
                            code
                            for code in report["verification_errors"]
                            if code in REASONS
                        ),
                        "analysis_model_unavailable",
                    )
                    if status == "unknown"
                    else None
                )
                self.store.finish(
                    row["attempt_id"],
                    status,
                    reason,
                    self._ref(checked, raw, selected.base_url),
                )
        except asyncio.CancelledError:
            self._interrupt(row["attempt_id"])
            raise
        except TimeoutError:
            self.store.finish(row["attempt_id"], "unknown", "gitlab_timeout")
        except SnapshotError as exc:
            status = (
                "stale"
                if exc.code == "revision_changed"
                else (
                    "unknown"
                    if exc.code in {"connection_changed", "not_configured"}
                    else "failure"
                )
            )
            self.store.finish(
                row["attempt_id"],
                status,
                exc.code if exc.code in REASONS else "gitlab_unavailable",
            )
        except ReportStorageError:
            self.store.finish(row["attempt_id"], "unknown", "gitlab_storage_error")
        except ServiceError as exc:
            if exc.code not in {
                "connection_changed",
                "not_configured",
                "gitlab_timeout",
                "gitlab_storage_error",
            }:
                self._interrupt(row["attempt_id"])
                raise
            if exc.code != "gitlab_storage_error":
                self.store.finish(row["attempt_id"], "unknown", exc.code)
        except BaseException:
            self._interrupt(row["attempt_id"])
            raise

    def cached(self, project: JsonObject, pin: JsonObject, url: str) -> dict | None:
        head = self.store.head(project, pin)
        if head is None:
            return None
        current = self._connection()
        account = self.store.current_account(current["resource_revision"])
        if (
            head["status"] in {"pending", "analyzing"}
            or head["report_ref"] is None
            or head["connection_revision"] != current["resource_revision"]
            or account is None
            or account["user_id"] != head["account"]["user_id"]
        ):
            raise refused("analysis_unknown")
        report, _, _ = self._owned(head["report_ref"], canonical_json(pin), pin)
        if report["web_url"] != url:
            raise ReportStorageError("recheck_result_mismatch")
        return report

    def inbox_items(self) -> dict:
        items = self.watcher.store.observations()
        current = self.watcher.plugin._store.status()
        account = self.store.current_account(current["resource_revision"])
        for key, head in self.store.heads().items():
            item = items.get(key)
            if item is None:
                continue
            item.update(
                status=head["status"],
                reason_code=head["reason_code"],
                finished_at=head["finished_at"],
                report_ref=None,
            )
            if (
                head["report_ref"] is not None
                and head["connection_revision"] == current["resource_revision"]
                and account is not None
                and account["user_id"] == head["account"]["user_id"]
                and head["project"]["instance_url"] == current["instance_url"]
            ):
                item["report_ref"] = {**head["report_ref"], "inbox_id": key}
            elif head["status"] not in {"pending", "analyzing"}:
                item.update(status="unknown", reason_code="account_changed")
        return items

    def projection_revision(self) -> int:
        current = self.watcher.plugin._store.status()
        return int(self.store.resource_revision()[2:]) + int(
            current["resource_revision"][1:]
        )

    def manual_reviews(self, payload: JsonObject) -> JsonObject:
        limit = identifier(exact(payload, {"limit"})["limit"])
        if limit > 8:
            raise refused("bad_request")
        current = self._connection()
        account = self.store.current_account(current["resource_revision"])
        claims = self.watcher.store.manual_claims()
        if len(claims) > 32:
            raise refused("unavailable")
        result = []
        used = 0
        deadline = time.monotonic() + 1
        for key, claim in claims.items():
            exact(claim, {"status", "report_id"})
            if claim["status"] not in {"analyzing", "done", "unknown"}:
                raise ReportStorageError("manual_claim_invalid")
            if claim["report_id"] is None:
                if claim["status"] == "done":
                    raise ReportStorageError("manual_claim_invalid")
                continue
            report, raw, project, pin = self._record(
                claim["report_id"],
                None,
                maximum=8 * 1024 * 1024 - used,
                claim_key=key,
                deadline=deadline,
            )
            used += len(raw.encode("utf-8"))
            if project["instance_url"] != current["instance_url"]:
                continue
            head = self.store.head(project, pin)
            is_prior = head is not None and head["report_ref"] is None
            binding = "unverified_legacy"
            recorded_account = None
            publication = self.store.publication(report["report_id"])
            if publication is not None:
                if (
                    publication["project"] != project
                    or publication["revision"] != pin
                    or publication["ref"]
                    != self._ref(report, raw, current["instance_url"])
                ):
                    raise ReportStorageError("publication_subject_mismatch")
                binding = "historical"
                if (
                    account is not None
                    and publication["connection_revision"]
                    == current["resource_revision"]
                    and account["user_id"] == publication["account"]["user_id"]
                ):
                    binding = "recorded_current_generation"
                    recorded_account = account
            if head is not None and head["report_ref"] is not None:
                binding = "historical"
                recorded_account = None
                if (
                    account is not None
                    and head["connection_revision"] == current["resource_revision"]
                    and account["user_id"] == head["account"]["user_id"]
                ):
                    binding = "recorded_current_generation"
                    recorded_account = account
                if head["report_ref"] is not None:
                    report, raw, _ = self._owned(
                        head["report_ref"],
                        canonical_json(pin),
                        pin,
                        maximum=8 * 1024 * 1024 - used,
                    )
                    used += len(raw.encode("utf-8"))
            if used > 8 * 1024 * 1024 or time.monotonic() >= deadline:
                raise refused("unavailable")
            result.append(
                {
                    "ref": self._ref(report, raw, current["instance_url"]),
                    "revision_json": canonical_json(pin),
                    "web_url": report["web_url"],
                    "status": report["status"],
                    "observed_at": report["observed_at"],
                    "account_binding": binding,
                    "account": recorded_account,
                    "is_prior": is_prior,
                }
            )
        result.sort(
            key=lambda row: (row["observed_at"], row["ref"]["report_id"]), reverse=True
        )
        return {
            "resource_revision": f"gm{self.watcher.store.observation_revision() + self.projection_revision()}",
            "items": result[:limit],
        }

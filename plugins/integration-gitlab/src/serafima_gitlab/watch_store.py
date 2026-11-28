"""Durable observations and one-attempt claims owned by the GitLab watcher."""

from __future__ import annotations

import base64
import copy
import fcntl
import json
import os
import re
import stat
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json

from .infrastructure.state_files import StateFiles
from .watch_contracts import (
    STATES,
    bad,
    canonical_sha256,
    configure_input,
    exact,
    identifier,
    project_ref,
    report_ref,
    revision,
    sha256,
)

MAX_PENDING = 50
MAX_ITEMS = 1000


def now() -> str:
    return datetime.now(UTC).isoformat()


class WatchStorageError(RuntimeError):
    pass


class WatchStore:
    def __init__(self, root: Path, instance: str) -> None:
        self.root = Path(root)
        self.instance = instance
        self._directory: int | None = None
        self._lock: int | None = None
        self._state: dict | None = None

    def open(self) -> None:
        if self._state is not None:
            return
        try:
            if not self.root.is_absolute() or any(
                path.is_symlink() for path in (self.root, *self.root.parents)
            ):
                raise WatchStorageError("Watch state path is not owned")
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            parent = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                try:
                    os.mkdir("watch", mode=0o700, dir_fd=parent)
                except FileExistsError:
                    pass
                self._directory = os.open(
                    "watch", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
                )
            finally:
                os.close(parent)
            info = os.fstat(self._directory)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError("watch directory ownership")
            files = StateFiles(self._directory)
            raw = files.read("ledger.json", 8 * 1024 * 1024)
            if raw is None and os.listdir(self._directory):
                raise ValueError("foreign nonempty watch directory")
            if raw is not None:
                self._decode(raw)
            self._lock = os.open(
                "watch.lock",
                os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                0o600,
                dir_fd=self._directory,
            )
            info = os.fstat(self._lock)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600
            ):
                raise ValueError("watch lock ownership")
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            raw = files.read("ledger.json", 8 * 1024 * 1024)
            self._state = self._initial() if raw is None else self._decode(raw)
            interrupted = False
            for item in self._state["items"].values():
                if item["status"] == "analyzing":
                    item.update(
                        status="unknown", reason_code="interrupted", finished_at=now()
                    )
                    interrupted = True
            for claim in self._state["manual_claims"].values():
                if claim["status"] == "analyzing":
                    claim["status"] = "unknown"
                    interrupted = True
            if interrupted:
                self._state["inbox_revision"] += 1
            if raw is None or interrupted:
                self._save(self._state)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self._state = None
        if self._lock is not None:
            os.close(self._lock)
            self._lock = None
        if self._directory is not None:
            os.close(self._directory)
            self._directory = None

    @contextmanager
    def recheck_files(self, *, create: bool = False):
        self._current()
        if self._directory is None or self._lock is None:
            raise WatchStorageError("Watch store closed")
        if create:
            os.mkdir("rechecks", mode=0o700, dir_fd=self._directory)
            os.fsync(self._directory)
        try:
            child = os.open(
                "rechecks",
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=self._directory,
            )
        except FileNotFoundError:
            if create:
                raise
            yield None
            return
        try:
            info = os.fstat(child)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError("recheck_directory_ownership")
            yield StateFiles(child)
        finally:
            os.close(child)

    def recheck_anchor(self, *, create: bool = False) -> bool:
        self._current()
        if self._directory is None or self._lock is None:
            raise WatchStorageError("Watch store closed")
        files = StateFiles(self._directory)
        expected = canonical_json(
            {"owner": "gitlab-rechecks", "schema": 1, "instance_id": self.instance}
        ).encode("utf-8")
        raw = files.read("rechecks-owner.json", 4096, private=True)
        if create:
            if raw is not None:
                raise ValueError("recheck_anchor_exists")
            files.write("rechecks-owner.json", expected)
            return True
        if raw is not None and raw != expected:
            raise ValueError("recheck_anchor_mismatch")
        return raw is not None

    def _initial(self) -> dict:
        return {
            "revision": 1,
            "inbox_revision": 1,
            "enabled": False,
            "project": None,
            "account": None,
            "seed_mr_iid": None,
            "baseline_complete": False,
            "baseline": {},
            "discoveries": {},
            "items": {},
            "manual_claims": {},
            "requests": {},
            "phase": "disabled",
            "reason_code": None,
            "last_scan_at": None,
            "next_scan_at": None,
        }

    def _decode(self, raw: bytes) -> dict:
        sealed = json.loads(raw)
        if (
            not isinstance(sealed, dict)
            or set(sealed) != {"owner", "schema", "instance_id", "payload", "sha256"}
            or sealed["owner"] != "gitlab-watch"
            or type(sealed["schema"]) is not int
            or sealed["schema"] != 1
            or sealed["instance_id"] != self.instance
            or canonical_sha256(sealed["payload"]) != sealed["sha256"]
        ):
            raise WatchStorageError("Watch ledger identity mismatch")
        value = sealed["payload"]
        if (
            not isinstance(value, dict)
            or set(value) != set(self._initial())
            or type(value["enabled"]) is not bool
            or type(value["baseline_complete"]) is not bool
            or type(value["revision"]) is not int
            or value["revision"] < 1
            or type(value["inbox_revision"]) is not int
            or value["inbox_revision"] < 1
        ):
            raise WatchStorageError("Watch ledger malformed")
        if (
            value["phase"]
            not in {"disabled", "initializing", "watching", "paused", "degraded"}
            or not all(
                isinstance(value[k], dict)
                for k in (
                    "baseline",
                    "discoveries",
                    "items",
                    "manual_claims",
                    "requests",
                )
            )
            or len(value["baseline"]) > 1000
            or len(value["discoveries"]) > MAX_PENDING
            or len(value["items"]) > MAX_ITEMS
            or len(value["requests"]) > 1000
            or len(value["manual_claims"]) > MAX_ITEMS
        ):
            raise WatchStorageError("Watch ledger limits")
        if value["enabled"]:
            project_ref(value["project"])
            account = exact(value["account"], {"user_id", "username"})
            identifier(account["user_id"])
            if not isinstance(account["username"], str):
                raise WatchStorageError("Watch account malformed")
        for key, item in value["items"].items():
            if (
                key != sha256(key)
                or not isinstance(item, dict)
                or item["inbox_id"] != key
                or item["status"] not in STATES
                or not isinstance(item.get("discovered_at"), str)
                or canonical_sha256(revision(item["revision"]))
                != item["revision_sha256"]
            ):
                raise WatchStorageError("Watch observation malformed")
            project_ref(item["project"])
            if key != self.subject_key(item["project"], item["revision"]):
                raise WatchStorageError("Watch observation key mismatch")
            if (
                item["revision"]["project_id"] != item["project"]["project_id"]
                or item["revision"]["mr_iid"] != item["mr_iid"]
            ):
                raise WatchStorageError("Watch subject mismatch")
            if item["report_ref"] is not None:
                report_ref(item["report_ref"])
        return value

    def _current(self) -> dict:
        if self._state is None:
            raise WatchStorageError("Watch store closed")
        return self._state

    def _save(self, value: dict) -> None:
        if self._directory is None:
            raise WatchStorageError("Watch store closed")
        sealed: JsonObject = {
            "owner": "gitlab-watch",
            "schema": 1,
            "instance_id": self.instance,
            "payload": value,
            "sha256": canonical_sha256(value),
        }
        raw = canonical_json(sealed).encode()
        if len(raw) > 8 * 1024 * 1024:
            raise WatchStorageError("Watch store capacity")
        StateFiles(self._directory).write("ledger.json", raw, replace=True)
        self._state = copy.deepcopy(value)

    def policy(self) -> dict:
        return copy.deepcopy(self._current())

    def inbox_full(self) -> bool:
        return len(self._current()["items"]) >= MAX_ITEMS

    def status(self) -> JsonObject:
        value = self._current()
        return cast(
            JsonObject,
            {
                "resource_revision": f"gw{value['revision']}",
                **{
                    k: copy.deepcopy(value[k])
                    for k in (
                        "enabled",
                        "phase",
                        "reason_code",
                        "project",
                        "account",
                        "baseline_complete",
                        "seed_mr_iid",
                        "last_scan_at",
                        "next_scan_at",
                    )
                },
                "pending_count": sum(
                    v["mode"] == "candidate" for v in value["discoveries"].values()
                )
                + sum(x["status"] == "pending" for x in value["items"].values()),
                "active_count": sum(
                    x["status"] == "analyzing" for x in value["items"].values()
                ),
                "unknown_count": sum(
                    x["status"] == "unknown" for x in value["items"].values()
                ),
                "poll_seconds": 15,
            },
        )

    def saved(self, payload: JsonObject) -> JsonObject | None:
        body = configure_input(payload)
        row = self._current()["requests"].get(body["request_id"])
        if row is None:
            return None
        if row["fingerprint"] != canonical_sha256(body):
            raise ServiceError(
                "request_id_conflict", "Запрос уже использован с другими данными", {}
            )
        return copy.deepcopy(row["receipt"])

    def configure(
        self,
        payload: JsonObject,
        account: JsonObject | None,
        project: JsonObject | None,
        seed: int | None,
    ) -> JsonObject:
        body = configure_input(payload)
        saved = self.saved(body)
        if saved is not None:
            return saved
        current = self._current()
        if body["expected_resource_revision"] != f"gw{current['revision']}":
            raise ServiceError(
                "stale_revision",
                "Наблюдение уже изменилось",
                {"current_resource_revision": f"gw{current['revision']}"},
            )
        if len(current["requests"]) >= 1000:
            raise ServiceError(
                "unavailable", "Достигнут предел запросов наблюдения", {}
            )
        if body["enabled"] and account is None:
            raise bad()
        value = copy.deepcopy(current)
        changed = (
            value["enabled"] != body["enabled"]
            or value["project"] != project
            or value["seed_mr_iid"] != seed
            or value["account"] != account
        )
        if changed:
            value.update(
                enabled=body["enabled"],
                project=project,
                seed_mr_iid=seed,
                account=account,
                revision=value["revision"] + 1,
                baseline_complete=False,
                baseline={},
                discoveries={},
                phase="initializing" if body["enabled"] else "disabled",
                reason_code=None,
                last_scan_at=None,
                next_scan_at=None,
            )
            for item in value["items"].values():
                if item["status"] in {"pending", "analyzing"}:
                    item.update(
                        status="unknown" if item["status"] == "analyzing" else "stale",
                        reason_code="watch_changed",
                        finished_at=now(),
                    )
                    value["inbox_revision"] += 1
        receipt = {
            "request_id": body["request_id"],
            "command_id": "watch_configure",
            "input": {"enabled": body["enabled"], "url": body["url"]},
            "before_revision": f"gw{current['revision']}",
            "resource_revision": f"gw{value['revision']}",
            "changed": changed,
            "result": {
                "enabled": value["enabled"],
                "project": copy.deepcopy(value["project"]),
                "seed_mr_iid": value["seed_mr_iid"],
            },
        }
        value["requests"][body["request_id"]] = {
            "fingerprint": canonical_sha256(body),
            "receipt": receipt,
        }
        self._save(value)
        return copy.deepcopy(receipt)

    def request(self, value: object) -> JsonObject:
        from .watch_contracts import request_id

        row = self._current()["requests"].get(request_id(value))
        return (
            {"status": "not_recorded"}
            if row is None
            else {"status": "done", "receipt": copy.deepcopy(row["receipt"])}
        )

    def phase(
        self,
        phase: str,
        reason: str | None,
        *,
        next_scan: str | None = None,
        scanned: bool = False,
    ) -> None:
        value = copy.deepcopy(self._current())
        value.update(phase=phase, reason_code=reason, next_scan_at=next_scan)
        if scanned:
            value["last_scan_at"] = now()
        self._save(value)

    def scan(self, rows: list[dict]) -> None:
        if len(rows) > 1000:
            raise WatchStorageError("Discovery limit")
        value = copy.deepcopy(self._current())
        if not value["enabled"]:
            return
        old = value["baseline"]
        initial = not value["baseline_complete"]
        if (
            initial
            and value["seed_mr_iid"] is not None
            and not any(row["mr_iid"] == value["seed_mr_iid"] for row in rows)
        ):
            seed = value["seed_mr_iid"]
            project = value["project"]
            rows = [
                *rows,
                {
                    "mr_iid": seed,
                    "mr_url": project["instance_url"]
                    + "/"
                    + project["path_with_namespace"]
                    + f"/-/merge_requests/{seed}",
                    "title": f"MR !{seed}",
                    "fingerprint": canonical_sha256({"seed": seed}),
                    "seed_only": True,
                    "head_sha": None,
                    "diff_refs": None,
                    "updated_at": None,
                },
            ]
        baseline = {}
        for row in rows:
            iid = str(row["mr_iid"])
            previous = old.get(iid)
            pin = None if previous is None else previous.get("full_revision")
            candidate = (
                initial
                and row["mr_iid"] == value["seed_mr_iid"]
                or not initial
                and previous is None
            )
            if previous is not None:
                candidate = (
                    candidate
                    or previous["head_sha"] is not None
                    and row["head_sha"] is not None
                    and previous["head_sha"] != row["head_sha"]
                    or previous["diff_refs"] is not None
                    and row["diff_refs"] is not None
                    and previous["diff_refs"] != row["diff_refs"]
                )
            probe = (
                pin is None
                or row["head_sha"] is None
                or previous is not None
                and previous["updated_at"] != row["updated_at"]
            )
            mode = "candidate" if candidate else "baseline" if pin is None else "probe"
            if candidate or probe:
                key = canonical_sha256(
                    {
                        "project": value["project"],
                        "iid": row["mr_iid"],
                        "fingerprint": row["fingerprint"],
                    }
                )
                pending = len(value["discoveries"]) + sum(
                    x["status"] == "pending" for x in value["items"].values()
                )
                if key not in value["discoveries"] and pending >= MAX_PENDING:
                    removable = (
                        next(
                            (
                                k
                                for k, v in value["discoveries"].items()
                                if v["mode"] != "candidate"
                            ),
                            None,
                        )
                        if candidate
                        else None
                    )
                    if removable is not None:
                        del value["discoveries"][removable]
                    else:
                        if previous is not None:
                            baseline[iid] = previous
                        continue
                if candidate or pending < 40 or key in value["discoveries"]:
                    value["discoveries"][key] = {
                        **row,
                        "mode": mode,
                        "project": copy.deepcopy(value["project"]),
                        "watch_revision": value["revision"],
                    }
            if not row.get("seed_only"):
                baseline[iid] = {**row, "full_revision": pin}
        value.update(baseline=baseline, baseline_complete=True)
        self._save(value)

    def discovery(self) -> tuple[str, dict] | None:
        value = self._current()
        if (
            not value["enabled"]
            or not value["baseline_complete"]
            or value["phase"] in {"paused", "disabled"}
        ):
            return None
        return next(
            (
                (k, copy.deepcopy(v))
                for k, v in sorted(
                    value["discoveries"].items(),
                    key=lambda pair: pair[1]["mode"] != "candidate",
                )
            ),
            None,
        )

    def resolved(self, key: str, expected: dict, full_revision: JsonObject) -> None:
        value = copy.deepcopy(self._current())
        if value["discoveries"].get(key) != expected:
            return
        full_revision = revision(full_revision)
        item_id = canonical_sha256(
            {"project": expected["project"], "revision": full_revision}
        )
        baseline = value["baseline"].get(str(expected["mr_iid"]))
        previous = baseline["full_revision"] if baseline is not None else None
        if baseline is not None:
            baseline["full_revision"] = full_revision
        if expected["mode"] != "candidate" and (
            previous is None or previous == full_revision
        ):
            del value["discoveries"][key]
            self._save(value)
            return
        if item_id not in value["items"]:
            if len(value["items"]) >= MAX_ITEMS:
                raise ServiceError(
                    "unavailable", "Достигнут предел входящих GitLab", {}
                )
            value["items"][item_id] = {
                "inbox_id": item_id,
                "project": expected["project"],
                "mr_iid": full_revision["mr_iid"],
                "mr_url": expected["mr_url"],
                "title": expected["title"],
                "revision": full_revision,
                "revision_sha256": canonical_sha256(full_revision),
                "status": "pending",
                "reason_code": None,
                "discovered_at": now(),
                "finished_at": None,
                "report_ref": None,
            }
            value["inbox_revision"] += 1
        del value["discoveries"][key]
        self._save(value)

    def discard(self, key: str) -> None:
        value = copy.deepcopy(self._current())
        value["discoveries"].pop(key, None)
        self._save(value)

    def claim(self) -> dict | None:
        value = copy.deepcopy(self._current())
        if (
            not value["enabled"]
            or not value["baseline_complete"]
            or value["phase"] in {"paused", "disabled"}
            or any(x["status"] == "analyzing" for x in value["items"].values())
        ):
            return None
        for item in value["items"].values():
            if item["status"] == "pending" and item["project"] == value["project"]:
                item["status"] = "analyzing"
                value["inbox_revision"] += 1
                self._save(value)
                return copy.deepcopy(item)
        return None

    def active(self, item_id: str, policy_revision: int) -> bool:
        value = self._current()
        return (
            value["enabled"]
            and value["revision"] == policy_revision
            and value["items"][item_id]["status"] == "analyzing"
        )

    def finish(
        self,
        item_id: str,
        status: str,
        reason: str | None,
        ref: JsonObject | None = None,
    ) -> None:
        value = copy.deepcopy(self._current())
        item = value["items"][item_id]
        if item["status"] != "analyzing":
            return
        if status not in STATES - {"pending", "analyzing"}:
            raise WatchStorageError("Invalid final observation")
        item.update(
            status=status, reason_code=reason, report_ref=ref, finished_at=now()
        )
        value["inbox_revision"] += 1
        self._save(value)

    def inbox(
        self, payload: JsonObject, *, items: dict | None = None, revision_delta: int = 0
    ) -> JsonObject:
        body = exact(payload, {"cursor", "limit"})
        limit = identifier(body["limit"])
        if limit > 50:
            raise bad()
        value = self._current()
        if items is not None:
            value = {
                **value,
                "items": items,
                "inbox_revision": value["inbox_revision"] + revision_delta,
            }
        current = f"gi{value['inbox_revision']}"
        # Offsets from the previous order cannot continue this page.
        cursor_revision = f"{current}/v2"
        after = len(value["items"])
        if body["cursor"] is not None:
            cursor = body["cursor"]
            if (
                not isinstance(cursor, str)
                or len(cursor) > 512
                or re.fullmatch(r"[A-Za-z0-9_-]+", cursor) is None
            ):
                raise bad()
            try:
                page = exact(
                    json.loads(
                        base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
                    ),
                    {"revision", "after"},
                )
                after = identifier(page["after"])
            except (ValueError, UnicodeError) as exc:
                raise bad() from exc
            if after > len(value["items"]):
                raise bad()
            if page["revision"] != cursor_revision:
                raise ServiceError(
                    "stale_page", "Входящие изменились. Обновите список", {}
                )
        rows = sorted(
            value["items"].values(),
            key=lambda item: (item["discovered_at"], item["inbox_id"]),
        )
        selected = copy.deepcopy(rows[max(0, after - limit) : after][::-1])
        for item in selected:
            item["revision_json"] = canonical_json(item.pop("revision"))
        next_after = after - len(selected)
        next_cursor = (
            base64.urlsafe_b64encode(
                canonical_json(
                    {"revision": cursor_revision, "after": next_after}
                ).encode()
            )
            .decode()
            .rstrip("=")
            if next_after > 0
            else None
        )
        return cast(
            JsonObject,
            {
                "resource_revision": current,
                "items": copy.deepcopy(selected),
                "next_cursor": next_cursor,
            },
        )

    @staticmethod
    def subject_key(project: JsonObject, pin: JsonObject) -> str:
        return canonical_sha256({"project": project, "revision": pin})

    def previous_attempt(self, project: JsonObject, pin: JsonObject) -> dict | None:
        key = self.subject_key(project, pin)
        value = self._current()
        manual = value["manual_claims"].get(key)
        item = value["items"].get(key)
        if item is not None and item["status"] not in {"pending", "analyzing"}:
            return {
                "status": item["status"],
                "report_id": (
                    item["report_ref"]["report_id"] if item["report_ref"] else None
                ),
            }
        return copy.deepcopy(manual)

    def observations(self) -> dict:
        return copy.deepcopy(self._current()["items"])

    def manual_claims(self) -> dict:
        value = self._current()["manual_claims"]
        try:
            for key, row in value.items():
                sha256(key)
                exact(row, {"status", "report_id"})
                if (
                    row["status"] not in {"analyzing", "done", "unknown"}
                    or row["status"] == "done"
                    and row["report_id"] is None
                ):
                    raise ValueError("manual_claim_invalid")
                if row["report_id"] is not None:
                    sha256(row["report_id"])
        except (ServiceError, ValueError, KeyError, TypeError) as exc:
            raise ServiceError(
                "gitlab_storage_error", "История проверок недоступна", {}
            ) from exc
        return copy.deepcopy(value)

    def observation_revision(self) -> int:
        return self._current()["inbox_revision"]

    def begin_manual(self, project: JsonObject, pin: JsonObject) -> None:
        value = copy.deepcopy(self._current())
        key = self.subject_key(project, pin)
        if self.previous_attempt(project, pin) is not None:
            raise ServiceError(
                "analysis_unknown",
                "Эта ревизия уже запускалась. Новый анализ автоматически не повторяется",
                {},
            )
        if len(value["manual_claims"]) >= MAX_ITEMS:
            raise ServiceError("unavailable", "Достигнут предел анализов GitLab", {})
        value["manual_claims"][key] = {"status": "analyzing", "report_id": None}
        self._save(value)

    def finish_manual(
        self, project: JsonObject, pin: JsonObject, report_id: str | None
    ) -> None:
        value = copy.deepcopy(self._current())
        key = self.subject_key(project, pin)
        value["manual_claims"][key] = {
            "status": "done" if report_id else "unknown",
            "report_id": report_id,
        }
        value["inbox_revision"] += 1
        self._save(value)

    def owned_report(self, supplied: JsonObject, *, items: dict | None = None) -> dict:
        ref = report_ref(supplied)
        row = (self._current()["items"] if items is None else items).get(
            ref["inbox_id"]
        )
        if (
            ref["provider_instance_id"] != self.instance
            or row is None
            or row["report_ref"] != ref
        ):
            raise ServiceError("not_found", "Отчёт не принадлежит этим входящим", {})
        return copy.deepcopy(row)

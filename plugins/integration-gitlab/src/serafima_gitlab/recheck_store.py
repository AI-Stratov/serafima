"""Bounded explicit-attempt history under the existing GitLab writer lease."""

from __future__ import annotations

import copy
import hashlib
import re
import uuid
from datetime import datetime

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json

from .recheck_contracts import (
    REASONS,
    STATES,
    command_input,
    command_receipt,
    strict_json,
    target_ref,
)
from .watch_contracts import exact, identifier, project_ref, request_id, revision, text
from .watch_store import WatchStore, now

MAX_ATTEMPTS = 1000
MAX_PUBLICATIONS = 1000
MAX_BYTES = 8 * 1024 * 1024
MAX_REVISION = 9999999999999
COMPLETION_RESERVE = 8192
ROW_KEYS = {
    "attempt_id",
    "sequence",
    "parent_attempt_id",
    "request",
    "fingerprint",
    "project",
    "revision",
    "account",
    "connection_revision",
    "status",
    "reason_code",
    "report_ref",
    "started_at",
    "finished_at",
    "receipt",
}


def unavailable() -> ServiceError:
    return ServiceError("gitlab_storage_error", "История перепроверок недоступна", {})


def _uuid(value: object) -> str:
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("attempt_identity")
    return value


def _time(value: object) -> None:
    if (
        not isinstance(value, str)
        or len(value) > 64
        or datetime.fromisoformat(value).tzinfo is None
    ):
        raise ValueError("attempt_time")


class RecheckStore:
    def __init__(self, owner: WatchStore) -> None:
        self.owner = owner
        self._state: dict | None = None
        self._persisted = False
        self._opened = False

    def open(self) -> None:
        if self._opened:
            return
        self._opened = True
        try:
            anchored = self.owner.recheck_anchor()
            with self.owner.recheck_files() as files:
                if files is None:
                    if anchored:
                        raise ValueError("attempt_subtree_missing")
                    self._state = {
                        "revision": 1,
                        "next_sequence": 1,
                        "attempts": {},
                        "checked_connection": None,
                        "publications": {},
                    }
                    return
                if not anchored:
                    raise ValueError("attempt_anchor_missing")
                raw = files.read("ledger.json", MAX_BYTES, private=True)
                if raw is None:
                    raise ValueError("attempt_ledger_missing")
                self._state = self._decode(raw)
                self._persisted = True
            value = copy.deepcopy(self._state)
            interrupted = False
            for row in value["attempts"].values():
                if row["status"] in {"pending", "analyzing"}:
                    row.update(
                        status="unknown", reason_code="interrupted", finished_at=now()
                    )
                    interrupted = True
            if interrupted:
                value["revision"] += 1
                self._save(value)
        except (OSError, ValueError, TypeError, KeyError, RecursionError, ServiceError):
            self._state = None

    def close(self) -> None:
        self._state = None
        self._opened = False
        self._persisted = False

    def _current(self) -> dict:
        if self._state is None:
            raise unavailable()
        return self._state

    @staticmethod
    def _fingerprint(value: JsonObject) -> str:
        return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()

    def _decode(self, raw: bytes) -> dict:
        sealed = exact(
            strict_json(raw), {"owner", "schema", "instance_id", "payload", "sha256"}
        )
        value = exact(
            sealed["payload"],
            {
                "revision",
                "next_sequence",
                "attempts",
                "checked_connection",
                "publications",
            },
        )
        if (
            sealed["owner"] != "gitlab-rechecks"
            or type(sealed["schema"]) is not int
            or sealed["schema"] != 1
            or sealed["instance_id"] != self.owner.instance
            or self._fingerprint(value) != sealed["sha256"]
            or type(value["revision"]) is not int
            or not 1 <= value["revision"] <= MAX_REVISION
            or type(value["next_sequence"]) is not int
            or not 1 <= value["next_sequence"] <= MAX_ATTEMPTS + 1
            or not isinstance(value["attempts"], dict)
            or len(value["attempts"]) > MAX_ATTEMPTS
            or not isinstance(value["publications"], dict)
            or len(value["publications"]) > MAX_PUBLICATIONS
        ):
            raise ValueError("attempt_ledger_identity")
        sequences = set()
        requests = set()
        active = 0
        checked = value["checked_connection"]
        if checked is not None:
            exact(checked, {"generation", "account"})
            self._connection(checked["generation"], checked["account"])
        for key, publication in value["publications"].items():
            exact(
                publication,
                {"project", "revision", "ref", "account", "connection_revision"},
            )
            self._scope(publication)
            if key != publication["ref"]["report_id"]:
                raise ValueError("publication_identity")
        for key, row in value["attempts"].items():
            exact(row, ROW_KEYS)
            if _uuid(key) != row["attempt_id"]:
                raise ValueError("attempt_identity")
            sequence = identifier(row["sequence"])
            if sequence >= value["next_sequence"] or sequence in sequences:
                raise ValueError("attempt_order")
            sequences.add(sequence)
            body = command_input(row["request"])
            if (
                body["request_id"] in requests
                or self._fingerprint(body) != row["fingerprint"]
            ):
                raise ValueError("attempt_request")
            requests.add(body["request_id"])
            project = project_ref(row["project"])
            pin = revision(row["revision"])
            ref = target_ref(body["prior_report"])
            if (
                ref["provider_instance_id"] != self.owner.instance
                or ref["instance_url"] != project["instance_url"]
                or ref["project_id"] != project["project_id"]
                or pin["project_id"] != project["project_id"]
                or pin["mr_iid"] != ref["mr_iid"]
                or canonical_json(pin) != body["revision_json"]
            ):
                raise ValueError("attempt_subject")
            self._connection(row["connection_revision"], row["account"])
            if (
                row["status"] not in STATES
                or row["reason_code"] is not None
                and row["reason_code"] not in REASONS
            ):
                raise ValueError("attempt_state")
            _time(row["started_at"])
            if row["status"] in {"pending", "analyzing"}:
                active += 1
                if (
                    row["finished_at"] is not None
                    or row["report_ref"] is not None
                    or row["reason_code"] is not None
                ):
                    raise ValueError("attempt_active")
            else:
                _time(row["finished_at"])
            if row["status"] in {"reviewed", "partial"} and row["report_ref"] is None:
                raise ValueError("attempt_report_missing")
            if row["report_ref"] is not None:
                final = target_ref(row["report_ref"])
                if any(final[k] != ref[k] for k in REF_SUBJECT_KEYS):
                    raise ValueError("attempt_report_subject")
            before = int(body["expected_resource_revision"][2:])
            if (
                row["receipt"] != command_receipt(body, key, f"gr{before + 1}")
                or before + 1 > value["revision"]
            ):
                raise ValueError("attempt_receipt")
            parent = row["parent_attempt_id"]
            if parent is not None:
                previous = value["attempts"].get(_uuid(parent))
                if (
                    previous is None
                    or previous["sequence"] >= sequence
                    or previous["project"] != project
                    or previous["revision"] != pin
                ):
                    raise ValueError("attempt_parent")
        if active > 1 or value["next_sequence"] != len(value["attempts"]) + 1:
            raise ValueError("attempt_capacity")
        return value

    def _scope(self, value: dict) -> None:
        project = project_ref(value["project"])
        pin = revision(value["revision"])
        ref = target_ref(value["ref"])
        self._connection(value["connection_revision"], value["account"])
        if (
            ref["provider_instance_id"] != self.owner.instance
            or ref["instance_url"] != project["instance_url"]
            or ref["project_id"] != project["project_id"]
            or pin["project_id"] != project["project_id"]
            or ref["mr_iid"] != pin["mr_iid"]
            or ref["revision_sha256"] != self._fingerprint(pin)
        ):
            raise ValueError("publication_subject")

    @staticmethod
    def _connection(generation, account) -> None:
        account = exact(account, {"user_id", "username"})
        identifier(account["user_id"])
        text(account["username"], 255)
        if (
            not isinstance(generation, str)
            or re.fullmatch(r"g[1-9][0-9]{0,12}", generation) is None
        ):
            raise ValueError("attempt_connection")

    def _encoded(self, value: dict) -> bytes:
        return canonical_json(
            {
                "owner": "gitlab-rechecks",
                "schema": 1,
                "instance_id": self.owner.instance,
                "payload": value,
                "sha256": self._fingerprint(value),
            }
        ).encode("utf-8")

    def _capacity(self, value: dict, reserve: int = 0) -> None:
        if (
            value["revision"] > MAX_REVISION
            or len(self._encoded(value)) + reserve > MAX_BYTES
        ):
            raise ServiceError(
                "unavailable", "Достигнут предел истории проверок GitLab", {}
            )

    def _save(self, value: dict) -> None:
        self._capacity(value)
        data = self._encoded(value)
        try:
            self._decode(data)
        except (ValueError, TypeError, KeyError, RecursionError, ServiceError) as exc:
            raise RuntimeError("Invalid GitLab recheck state transition") from exc
        try:
            if self._persisted:
                if not self.owner.recheck_anchor():
                    raise unavailable()
            else:
                self.owner.recheck_anchor(create=True)
            with self.owner.recheck_files(create=not self._persisted) as files:
                if (
                    files is None
                    or self._persisted
                    and files.read("ledger.json", MAX_BYTES, private=True) is None
                ):
                    raise unavailable()
                files.write("ledger.json", data, replace=self._persisted)
            self._persisted = True
            self._state = value
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            RecursionError,
            ServiceError,
        ) as exc:
            self._state = None
            raise unavailable() from exc

    def resource_revision(self) -> str:
        return f"gr{self._current()['revision']}"

    def checked(self, generation: str, account: JsonObject) -> None:
        expected = {"generation": generation, "account": account}
        if self._current()["checked_connection"] == expected:
            return
        value = copy.deepcopy(self._current())
        value["checked_connection"] = copy.deepcopy(expected)
        value["revision"] += 1
        self._save(value)

    def current_account(self, generation: str) -> JsonObject | None:
        checked = self._current()["checked_connection"]
        return (
            copy.deepcopy(checked["account"])
            if checked is not None and checked["generation"] == generation
            else None
        )

    def publication(self, report_id: str) -> dict | None:
        return copy.deepcopy(self._current()["publications"].get(report_id))

    def preflight_publication(
        self, project: JsonObject, pin: JsonObject, account: JsonObject, generation: str
    ) -> None:
        checkpoint = copy.deepcopy(self._current())
        if any(
            row["status"] in {"pending", "analyzing"}
            for row in checkpoint["attempts"].values()
        ):
            raise ServiceError("unavailable", "Перепроверка уже принята", {})
        if len(checkpoint["publications"]) >= MAX_PUBLICATIONS:
            raise ServiceError(
                "unavailable", "Достигнут предел сохранённых проверок GitLab", {}
            )
        checked = {"generation": generation, "account": copy.deepcopy(account)}
        if checkpoint["checked_connection"] != checked:
            checkpoint["checked_connection"] = checked
            checkpoint["revision"] += 1
        value = copy.deepcopy(checkpoint)
        key = next(
            f"{number:064x}"
            for number in range(MAX_PUBLICATIONS + 1)
            if f"{number:064x}" not in value["publications"]
        )
        value["publications"][key] = {
            "project": project,
            "revision": pin,
            "account": account,
            "connection_revision": generation,
            "ref": {
                "provider_instance_id": self.owner.instance,
                "instance_url": project["instance_url"],
                "project_id": pin["project_id"],
                "mr_iid": pin["mr_iid"],
                "revision_sha256": self._fingerprint(pin),
                "report_id": key,
                "report_sha256": "0" * 64,
            },
        }
        value["revision"] += 1
        self._capacity(value, COMPLETION_RESERVE)
        self._save(checkpoint)

    def publish(
        self,
        project: JsonObject,
        pin: JsonObject,
        account: JsonObject,
        generation: str,
        ref: JsonObject,
    ) -> None:
        value = copy.deepcopy(self._current())
        publication = {
            "project": project,
            "revision": pin,
            "account": account,
            "connection_revision": generation,
            "ref": ref,
        }
        self._scope(publication)
        previous = value["publications"].get(ref["report_id"])
        if previous == publication:
            return
        if (
            previous is not None
            and previous["account"]["user_id"] != account["user_id"]
        ):
            raise ServiceError(
                "account_changed", "Аккаунт сохранённой проверки изменился", {}
            )
        if previous is None and len(value["publications"]) >= MAX_PUBLICATIONS:
            raise ServiceError(
                "unavailable", "Достигнут предел сохранённых проверок GitLab", {}
            )
        value["publications"][ref["report_id"]] = copy.deepcopy(publication)
        value["checked_connection"] = {
            "generation": generation,
            "account": copy.deepcopy(account),
        }
        value["revision"] += 1
        self._save(value)

    def saved(self, body: JsonObject) -> JsonObject | None:
        for row in self._current()["attempts"].values():
            if row["request"]["request_id"] == body["request_id"]:
                if row["fingerprint"] != self._fingerprint(body):
                    raise ServiceError(
                        "request_id_conflict",
                        "Идентификатор перепроверки уже использован",
                        {},
                    )
                return copy.deepcopy(row["receipt"])
        return None

    def request(self, value: object) -> JsonObject:
        selected = request_id(value)
        for row in self._current()["attempts"].values():
            if row["request"]["request_id"] == selected:
                return {
                    "status": "done",
                    "receipt": copy.deepcopy(row["receipt"]),
                }
        return {"status": "not_recorded"}

    def head(self, project: JsonObject, pin: JsonObject) -> dict | None:
        rows = [
            row
            for row in self._current()["attempts"].values()
            if row["project"] == project and row["revision"] == pin
        ]
        return (
            copy.deepcopy(max(rows, key=lambda row: row["sequence"])) if rows else None
        )

    def heads(self) -> dict:
        result: dict[str, dict] = {}
        for row in self._current()["attempts"].values():
            key = self.owner.subject_key(row["project"], row["revision"])
            if key not in result or row["sequence"] > result[key]["sequence"]:
                result[key] = row
        return copy.deepcopy(result)

    def owns(self, ref: JsonObject, pin: JsonObject) -> bool:
        return any(
            row["revision"] == pin
            and (row["request"]["prior_report"] == ref or row["report_ref"] == ref)
            for row in self._current()["attempts"].values()
        )

    def preflight(self, body: JsonObject) -> None:
        value = self._current()
        if body["expected_resource_revision"] != self.resource_revision():
            raise ServiceError(
                "stale_revision", "История перепроверок уже изменилась", {}
            )
        if (
            value["revision"] >= MAX_REVISION
            or len(value["attempts"]) >= MAX_ATTEMPTS
            or any(
                row["status"] in {"pending", "analyzing"}
                for row in value["attempts"].values()
            )
        ):
            raise ServiceError("unavailable", "Перепроверка сейчас недоступна", {})

    def admit(
        self,
        body: JsonObject,
        project: JsonObject,
        pin: JsonObject,
        account: JsonObject,
        generation: str,
    ) -> JsonObject:
        self.preflight(body)
        value = copy.deepcopy(self._current())
        parent = self.head(project, pin)
        key = str(uuid.uuid4())
        value["revision"] += 1
        value["checked_connection"] = {
            "generation": generation,
            "account": copy.deepcopy(account),
        }
        receipt = command_receipt(body, key, f"gr{value['revision']}")
        value["attempts"][key] = {
            "attempt_id": key,
            "sequence": value["next_sequence"],
            "parent_attempt_id": parent["attempt_id"] if parent else None,
            "request": copy.deepcopy(body),
            "fingerprint": self._fingerprint(body),
            "project": copy.deepcopy(project),
            "revision": copy.deepcopy(pin),
            "account": copy.deepcopy(account),
            "connection_revision": generation,
            "status": "pending",
            "reason_code": None,
            "report_ref": None,
            "started_at": now(),
            "finished_at": None,
            "receipt": receipt,
        }
        value["next_sequence"] += 1
        self._capacity(value, COMPLETION_RESERVE)
        self._save(value)
        return copy.deepcopy(receipt)

    def claim(self) -> dict | None:
        value = copy.deepcopy(self._current())
        for row in value["attempts"].values():
            if row["status"] == "pending":
                row["status"] = "analyzing"
                value["revision"] += 1
                self._save(value)
                return copy.deepcopy(row)
        return None

    def finish(
        self, key: str, status: str, reason: str | None, ref: JsonObject | None = None
    ) -> None:
        value = copy.deepcopy(self._current())
        row = value["attempts"][key]
        if row["status"] not in {"pending", "analyzing"}:
            return
        row.update(
            status=status,
            reason_code=reason,
            report_ref=copy.deepcopy(ref),
            finished_at=now(),
        )
        value["revision"] += 1
        self._save(value)

    def interrupt(self) -> None:
        if self._state is None:
            return
        for row in tuple(self._current()["attempts"].values()):
            if row["status"] in {"pending", "analyzing"}:
                self.finish(row["attempt_id"], "unknown", "interrupted")

    @staticmethod
    def public(row: dict | None) -> JsonObject | None:
        if row is None:
            return None
        return {
            key: copy.deepcopy(row[key])
            for key in (
                "attempt_id",
                "status",
                "reason_code",
                "report_ref",
                "started_at",
                "finished_at",
            )
        } | {"request_id": row["request"]["request_id"]}


REF_SUBJECT_KEYS = {
    "provider_instance_id",
    "instance_url",
    "project_id",
    "mr_iid",
    "revision_sha256",
}

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from ..domain.ports import ReportStorageError
from .state_files import state_directory


def strict_json(raw: str | bytes) -> object:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate_json_key")
            result[key] = value
        return result

    def constant(value):
        raise ValueError("nonfinite_json")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def _encoded(value: dict) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


class ReportStore:
    def __init__(self, state_dir: Path) -> None:
        self._state_dir = state_dir

    def _decode(self, data: bytes | None) -> dict:
        if data is None:
            raise ReportStorageError("invalid_report_file")
        value = strict_json(data)
        if not isinstance(value, dict):
            raise ReportStorageError("invalid_report_file")
        return value

    def latest(self, project_id: int, mr_iid: int) -> dict | None:
        try:
            try:
                with state_directory(
                    self._state_dir, ("reviews", "latest"), create=False
                ) as files:
                    pointer = files.read(f"{project_id}-{mr_iid}.json", 8 * 1024 * 1024)
            except FileNotFoundError:
                return None
            if pointer is None:
                return None
            value = self._decode(pointer)
            if set(value) != {"report_id"}:
                raise ReportStorageError("invalid_report_pointer")
            identifier = value["report_id"]
            if (
                not isinstance(identifier, str)
                or re.fullmatch(r"[0-9a-f]{64}", identifier) is None
            ):
                raise ReportStorageError("invalid_report_pointer")
            return self.read_exact(identifier, project_id, mr_iid)[0]
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise ReportStorageError("report_read_failed") from exc

    def read_exact(
        self, identifier: str, project_id: int, mr_iid: int
    ) -> tuple[dict, str]:
        report, raw = self.read_claimed(identifier)
        pin = report.get("revision")
        if (
            not isinstance(pin, dict)
            or pin.get("project_id") != project_id
            or pin.get("mr_iid") != mr_iid
        ):
            raise ReportStorageError("invalid_report_identity")
        return report, raw

    def read_claimed(
        self, identifier: str, *, maximum: int = 8 * 1024 * 1024
    ) -> tuple[dict, str]:
        """The caller first verifies this identifier against an owned durable claim."""
        if (
            not isinstance(identifier, str)
            or re.fullmatch(r"[0-9a-f]{64}", identifier) is None
        ):
            raise ReportStorageError("invalid_report_identity")
        try:
            with state_directory(self._state_dir, ("reviews",), create=False) as files:
                data = files.read(f"{identifier}.json", min(maximum, 8 * 1024 * 1024))
            report = self._decode(data)
            payload = {
                key: value for key, value in report.items() if key != "report_id"
            }
            if (
                report.get("report_id") != identifier
                or hashlib.sha256(_encoded(payload)).hexdigest() != identifier
                or report.get("schema") != "serafima.gitlab-review/1"
                or not isinstance(report.get("findings"), list)
            ):
                raise ReportStorageError("invalid_report_identity")
            assert data is not None
            return report, data.decode("utf-8")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise ReportStorageError("report_read_failed") from exc

    def save(self, report: dict) -> dict:
        payload = {key: value for key, value in report.items() if key != "report_id"}
        identifier = hashlib.sha256(_encoded(payload)).hexdigest()
        value = {**payload, "report_id": identifier}
        data = _encoded(value)
        if len(data) > 8 * 1024 * 1024:
            raise ReportStorageError("report_size_limit")
        try:
            with state_directory(self._state_dir, ("reviews",), create=True) as files:
                files.write(f"{identifier}.json", data, replace=False)
            if value["status"] in ("reviewed", "partial"):
                revision = value["revision"]
                with state_directory(
                    self._state_dir, ("reviews", "latest"), create=True
                ) as files:
                    files.write(
                        f"{revision['project_id']}-{revision['mr_iid']}.json",
                        _encoded({"report_id": identifier}),
                        replace=True,
                    )
        except (OSError, ValueError) as exc:
            raise ReportStorageError("report_write_failed") from exc
        return value

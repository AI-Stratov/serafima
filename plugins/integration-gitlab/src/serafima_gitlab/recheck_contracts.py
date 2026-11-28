"""Closed identities and immutable admission receipts for explicit rechecks."""

from __future__ import annotations

import hashlib
import json
import re
from typing import cast

from serafima_plugin_api import JsonObject
from serafima_plugin_api.context import canonical_json

from .watch_contracts import (
    bad,
    exact,
    identifier,
    request_id,
    revision,
    sha256,
    text,
)

REF_KEYS = {
    "provider_instance_id",
    "instance_url",
    "project_id",
    "mr_iid",
    "revision_sha256",
    "report_id",
    "report_sha256",
}
STATES = {"pending", "analyzing", "reviewed", "partial", "stale", "unknown", "failure"}
REASONS = {
    "interrupted",
    "connection_changed",
    "revision_changed",
    "account_changed",
    "origin_changed",
    "not_configured",
    "gitlab_timeout",
    "gitlab_unavailable",
    "gitlab_storage_error",
    "invalid_source_anchors",
    "semantic_verification_unknown",
    "current_revision_unavailable",
    *(
        f"{stage}_{reason}"
        for stage in ("analysis", "verification")
        for reason in (
            "invalid_json",
            "invalid_output",
            "incomplete_output",
            "context_budget",
            "model_unavailable",
        )
    ),
}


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


def target_ref(value: object) -> JsonObject:
    item = exact(value, REF_KEYS)
    result: JsonObject = {
        "provider_instance_id": text(item["provider_instance_id"], 64),
        "instance_url": text(item["instance_url"], 2048),
        "project_id": identifier(item["project_id"]),
        "mr_iid": identifier(item["mr_iid"]),
    }
    for key in ("revision_sha256", "report_id", "report_sha256"):
        result[key] = sha256(item[key])
    return result


def pin_json(raw: object, ref: JsonObject) -> tuple[str, JsonObject]:
    if not isinstance(raw, str):
        raise bad()
    try:
        data = raw.encode("utf-8")
        if (
            len(data) > 4096
            or hashlib.sha256(data).hexdigest() != ref["revision_sha256"]
        ):
            raise bad()
        pin = revision(strict_json(raw))
        if (
            canonical_json(pin) != raw
            or pin["project_id"] != ref["project_id"]
            or pin["mr_iid"] != ref["mr_iid"]
        ):
            raise bad()
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise bad() from exc
    return raw, pin


def resource_revision(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"gr[1-9][0-9]{0,12}", value) is None:
        raise bad()
    return value


def read_input(
    value: object, key: str = "prior_report"
) -> tuple[JsonObject, str, JsonObject]:
    body = exact(value, {key, "revision_json"})
    ref = target_ref(body[key])
    raw, pin = pin_json(body["revision_json"], ref)
    return ref, raw, pin


def command_input(value: object) -> JsonObject:
    body = exact(
        value,
        {"request_id", "expected_resource_revision", "prior_report", "revision_json"},
    )
    ref = target_ref(body["prior_report"])
    raw, _ = pin_json(body["revision_json"], ref)
    return {
        "request_id": request_id(body["request_id"]),
        "expected_resource_revision": resource_revision(
            body["expected_resource_revision"]
        ),
        "prior_report": ref,
        "revision_json": raw,
    }


def command_receipt(body: JsonObject, attempt_id: str, after: str) -> JsonObject:
    return {
        "request_id": body["request_id"],
        "command_id": "recheck_unknown",
        "input": {
            "prior_report": body["prior_report"],
            "revision_json": body["revision_json"],
        },
        "before_revision": body["expected_resource_revision"],
        "resource_revision": after,
        "changed": True,
        "result": {
            "attempt_id": attempt_id,
            "status": "pending",
            "prior_report": cast(JsonObject, body["prior_report"]),
        },
    }

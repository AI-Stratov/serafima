"""Closed public values and canonical identities for the GitLab inbox."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict
from enum import StrEnum
from typing import cast
from urllib.parse import urlsplit

import httpx

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json

from .domain.models import Revision

MAX_ID = 2**53 - 1
MAX_WATCH_PROJECTS = 16
STATES = {
    "awaiting_confirmation",
    "pending",
    "analyzing",
    "reviewed",
    "partial",
    "stale",
    "unknown",
    "failure",
}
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
REVISION_KEYS = {
    "project_id",
    "mr_iid",
    "source_project_id",
    "target_project_id",
    "version_id",
    "base_sha",
    "start_sha",
    "head_sha",
}
REF_KEYS = {
    "provider_instance_id",
    "inbox_id",
    "instance_url",
    "project_id",
    "mr_iid",
    "revision_sha256",
    "report_id",
    "report_sha256",
}


class WatchRelation(StrEnum):
    PROJECT = "project"
    AUTHOR = "author"
    ASSIGNED = "assigned"


class PublicationState(StrEnum):
    SENDING = "sending"
    UNKNOWN = "unknown"
    REJECTED = "rejected"
    PUBLISHED = "published"


def bad() -> ServiceError:
    return ServiceError("bad_request", "Некорректные данные наблюдения GitLab", {})


def exact(value: object, keys: set[str]) -> JsonObject:
    if not isinstance(value, dict) or set(value) != keys:
        raise bad()
    return cast(JsonObject, value)


def identifier(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_ID:
        raise bad()
    return value


def text(value: object, maximum: int = 512) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= maximum:
        raise bad()
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise bad() from exc
    if any(ord(c) < 32 for c in value):
        raise bad()
    return value


def request_id(value: object) -> str:
    return text(value, 128)


def resource_revision(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"gw[1-9][0-9]{0,12}", value) is None:
        raise bad()
    return value


def sha256(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise bad()
    return value


def canonical_sha256(value: JsonObject) -> str:
    try:
        return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
    except (ValueError, UnicodeError) as exc:
        raise bad() from exc


def project_ref(value: object) -> JsonObject:
    item = exact(value, {"instance_url", "project_id", "path_with_namespace"})
    url = text(item["instance_url"], 2048)
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise bad() from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or port == 0
        or any(c.isspace() for c in url)
    ):
        raise bad()
    if any(part in {".", ".."} for part in parsed.path.split("/")):
        raise bad()
    path = text(item["path_with_namespace"])
    if len(path.split("/")) < 2 or any(
        re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) is None
        or part in {".", ".."}
        for part in path.split("/")
    ):
        raise bad()
    try:
        normalized = str(httpx.URL(url)).rstrip("/")
    except httpx.InvalidURL as exc:
        raise bad() from exc
    return {
        "instance_url": normalized,
        "project_id": identifier(item["project_id"]),
        "path_with_namespace": path,
    }


def revision(value: object) -> JsonObject:
    item = exact(value, REVISION_KEYS)
    result: JsonObject = {}
    for key in ("project_id", "mr_iid", "target_project_id", "version_id"):
        result[key] = identifier(item[key])
    result["source_project_id"] = (
        None
        if item["source_project_id"] is None
        else identifier(item["source_project_id"])
    )
    if result["target_project_id"] != result["project_id"]:
        raise bad()
    for key in ("base_sha", "start_sha", "head_sha"):
        value = item[key]
        if (
            not isinstance(value, str)
            or re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value) is None
        ):
            raise bad()
        result[key] = value
    return result


def revision_value(value: Revision) -> JsonObject:
    return revision(asdict(value))


def report_ref(value: object) -> JsonObject:
    item = exact(value, REF_KEYS)
    result = dict(item)
    result["provider_instance_id"] = text(item["provider_instance_id"], 64)
    for key in ("inbox_id", "revision_sha256", "report_id", "report_sha256"):
        result[key] = sha256(item[key])
    result["project_id"] = identifier(item["project_id"])
    result["mr_iid"] = identifier(item["mr_iid"])
    result["instance_url"] = text(item["instance_url"], 2048)
    return cast(JsonObject, result)


def configure_input(value: object) -> JsonObject:
    common = {"request_id", "expected_resource_revision", "enabled"}
    scoped = isinstance(value, dict) and "urls" in value
    item = exact(
        value,
        common | ({"urls", "discover_account", "auto_publish"} if scoped else {"url"}),
    )
    if type(item["enabled"]) is not bool:
        raise bad()
    result: JsonObject = {
        "request_id": request_id(item["request_id"]),
        "expected_resource_revision": resource_revision(
            item["expected_resource_revision"]
        ),
        "enabled": item["enabled"],
    }
    if scoped:
        urls = item["urls"]
        if not isinstance(urls, list) or len(urls) > MAX_WATCH_PROJECTS:
            raise bad()
        checked_urls = [text(url, 2048) for url in urls]
        if len(set(checked_urls)) != len(checked_urls):
            raise bad()
        discover = item["discover_account"]
        publish = item["auto_publish"]
        if type(discover) is not bool or type(publish) is not bool:
            raise bad()
        if item["enabled"] and not (checked_urls or discover):
            raise bad()
        if not item["enabled"] and (checked_urls or discover or publish):
            raise bad()
        result.update(
            urls=checked_urls, discover_account=discover, auto_publish=publish
        )
        return result
    result["url"] = text(item["url"], 2048) if item["enabled"] else None
    if not item["enabled"] and item["url"] is not None:
        raise bad()
    return result

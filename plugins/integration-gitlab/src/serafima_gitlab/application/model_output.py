from __future__ import annotations

import json
from typing import NoReturn, cast

from ..domain.findings import Candidate, Decision, Severity, Verdict
from ..domain.models import Side


class ModelOutputError(ValueError):
    pass


def _constant(value: str) -> NoReturn:
    raise ModelOutputError("invalid_json")


def _json(text: str) -> dict:
    def pairs(items: list[tuple[str, object]]) -> dict:
        result: dict = {}
        for key, value in items:
            if key in result:
                raise ModelOutputError("duplicate_json_key")
            result[key] = value
        return result

    if isinstance(text, str):
        stripped = text.strip()
        lines = stripped.split("\n")
        if lines[0] in {"```json", "```json\r"} and lines[-1] == "```":
            text = "\n".join(lines[1:-1])
    try:
        value = json.loads(
            text,
            object_pairs_hook=pairs,
            parse_constant=_constant,
        )
    except (json.JSONDecodeError, RecursionError, TypeError) as exc:
        raise ModelOutputError("invalid_json") from exc
    if not isinstance(value, dict):
        raise ModelOutputError("invalid_json_root")
    return value


def model_text(output: dict) -> str:
    message = output.get("message")
    if (
        output.get("finish_reason") != "stop"
        or not isinstance(message, dict)
        or message.get("role") != "assistant"
        or message.get("tool_calls") != []
        or not isinstance(message.get("content"), str)
        or not message["content"].strip()
    ):
        raise ModelOutputError("incomplete_model_output")
    return message["content"]


def _text(value: object, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ModelOutputError("invalid_text_field")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ModelOutputError("invalid_text_encoding") from exc
    return value


def candidates(text: str) -> tuple[Candidate, ...]:
    value = _json(text)
    if set(value) != {"findings"}:
        raise ModelOutputError("invalid_analysis_keys")
    entries = value["findings"]
    if not isinstance(entries, list) or len(entries) > 10:
        raise ModelOutputError("invalid_findings")
    result = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {
            "severity",
            "title",
            "explanation",
            "suggestion",
            "path",
            "side",
            "start_line",
            "end_line",
        }:
            raise ModelOutputError("invalid_finding_keys")
        if entry["severity"] not in ("P1", "P2", "P3") or entry["side"] not in (
            "old",
            "new",
        ):
            raise ModelOutputError("invalid_finding_enum")
        start, end = entry["start_line"], entry["end_line"]
        if type(start) is not int or type(end) is not int or not 1 <= start <= end:
            raise ModelOutputError("invalid_line_range")
        result.append(
            Candidate(
                cast(Severity, entry["severity"]),
                _text(entry["title"], 240),
                _text(entry["explanation"], 2000),
                _text(entry["suggestion"], 2000),
                _text(entry["path"], 4096),
                cast(Side, entry["side"]),
                start,
                end,
            )
        )
    return tuple(result)


def decisions(text: str, finding_ids: set[str]) -> tuple[Decision, ...]:
    value = _json(text)
    if set(value) != {"decisions"} or not isinstance(value["decisions"], list):
        raise ModelOutputError("invalid_review_keys")
    result = []
    seen: set[str] = set()
    for entry in value["decisions"]:
        if not isinstance(entry, dict) or set(entry) != {
            "finding_id",
            "verdict",
            "reason",
        }:
            raise ModelOutputError("invalid_decision_keys")
        identifier = entry["finding_id"]
        if (
            not isinstance(identifier, str)
            or identifier not in finding_ids
            or identifier in seen
        ):
            raise ModelOutputError("invalid_decision_identity")
        if entry["verdict"] not in ("supported", "rejected", "unknown"):
            raise ModelOutputError("invalid_review_verdict")
        result.append(
            Decision(
                identifier,
                cast(Verdict, entry["verdict"]),
                _text(entry["reason"], 2000),
            )
        )
        seen.add(identifier)
    if seen != finding_ids:
        raise ModelOutputError("missing_decision")
    return tuple(result)

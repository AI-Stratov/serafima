from __future__ import annotations

from dataclasses import dataclass

from serafima_plugin_api.context import JsonObject

MAX_REQUEST_ID_LENGTH = 256


@dataclass
class CallDiagnostics:
    endpoint_url: str
    requested_alias: str
    wire_body: JsonObject
    request_sha256: str
    queue_wait_ms: float | None = None
    status: int | None = None
    total_ms: float | None = None
    request_elapsed_ms: float | None = None
    first_event_ms: float | None = None
    first_content_ms: float | None = None
    response_bytes: int = 0
    response_sha256: str | None = None
    stream_complete: bool = False
    reasoning_seen: bool = False
    discarded_partial_calls: int = 0
    observed_model: str | None = None
    system_fingerprint: str | None = None
    usage: JsonObject | None = None
    finish_reason: str | None = None
    provider_finish_reason: str | None = None
    provider_request_id: str | None = None
    http_attempt_started: int = 0
    error_code: str | None = None


def request_event(d: CallDiagnostics) -> JsonObject:
    return {
        "endpoint_url": d.endpoint_url,
        "requested_alias": d.requested_alias,
        "wire_body": d.wire_body,
        "request_sha256": d.request_sha256,
        "queue_wait_ms": d.queue_wait_ms,
    }


def response_event(d: CallDiagnostics) -> JsonObject:
    return {
        "status": d.status,
        "requested_alias": d.requested_alias,
        "observed_model": d.observed_model,
        "system_fingerprint": d.system_fingerprint,
        "usage": d.usage,
        "provider_request_id": d.provider_request_id,
        "finish_reason": d.finish_reason,
        "provider_finish_reason": d.provider_finish_reason,
        "total_ms": d.total_ms,
        "request_elapsed_ms": d.request_elapsed_ms,
        "first_event_ms": d.first_event_ms,
        "first_content_ms": d.first_content_ms,
        "response_bytes": d.response_bytes,
        "response_sha256": d.response_sha256,
        "stream_complete": d.stream_complete,
        "reasoning_seen": d.reasoning_seen,
        "discarded_partial_calls": d.discarded_partial_calls,
        "http_attempt_started": d.http_attempt_started,
        "error_code": d.error_code,
    }

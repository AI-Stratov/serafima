from __future__ import annotations

from dataclasses import dataclass

from domain.runtime.status import CallState

REDACTED_JSON = '{"redacted":true}'


@dataclass(frozen=True)
class CallRecord:
    call_id: str
    run_id: str
    parent_call_id: str | None
    epoch: str
    caller_instance: str | None
    provider_instance: str
    contract: str
    input: str
    started_at: str
    state: CallState = CallState.RUNNING
    finished_at: str | None = None
    result: str | None = None
    error: str | None = None

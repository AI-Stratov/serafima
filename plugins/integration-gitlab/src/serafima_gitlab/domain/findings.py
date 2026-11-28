from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .models import Side

Severity = Literal["P1", "P2", "P3"]
Verdict = Literal["supported", "rejected", "unknown"]


@dataclass(frozen=True, slots=True)
class Candidate:
    severity: Severity
    title: str
    explanation: str
    suggestion: str
    path: str
    side: Side
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class Finding:
    finding_id: str
    fingerprint: str
    candidate: Candidate
    project_id: int
    commit_sha: str
    blob_sha256: str
    excerpt_sha256: str
    quote: str
    source_url: str


@dataclass(frozen=True, slots=True)
class Decision:
    finding_id: str
    verdict: Verdict
    reason: str


@dataclass(frozen=True, slots=True)
class CoverageGap:
    path: str
    reason: str

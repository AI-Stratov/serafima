"""Strict model JSON accepts only raw objects or one complete JSON fence."""

import json
from dataclasses import asdict

import pytest

from serafima_gitlab.application.model_output import (
    ModelOutputError,
    candidates,
    decisions,
)

from test_review_evidence import candidate


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_complete_json_fence_preserves_analysis_and_review(newline):
    analysis = json.dumps({"findings": [asdict(candidate(title="Literal ``` code"))]})
    review = json.dumps(
        {
            "decisions": [
                {
                    "finding_id": "a",
                    "verdict": "supported",
                    "reason": "Literal ``` code",
                }
            ]
        }
    )
    wrap = lambda value: f" \n```json{newline}{value}{newline}```\n "
    assert candidates(wrap(analysis)) == candidates(analysis)
    assert decisions(wrap(review), {"a"}) == decisions(review, {"a"})


@pytest.mark.parametrize(
    "value",
    [
        '```json\n{"findings": []}\n```',
        '```json\n{\n "findings": []\n}\n```',
    ],
)
def test_complete_empty_analysis_fence(value):
    assert candidates(value) == ()


@pytest.mark.parametrize(
    "value",
    [
        'Prose\n```json\n{"findings": []}\n```',
        '```json\n{"findings": []}\n```\nProse',
        '```json\n{"findings": []}\n```\n```json\n{}\n```',
        '```json\n```json\n{"findings": []}\n```\n```',
        '```json\n{"findings": []}',
        '```\n{"findings": []}\n```',
        '```javascript\n{"findings": []}\n```',
        '```JSON\n{"findings": []}\n```',
        '```json {"findings": []}```',
        '```json\n{"findings": []} {}\n```',
        '```json\n{"findings": [], "findings": []}\n```',
        '```json\n{"findings": NaN}\n```',
        "```json\n[]\n```",
        '```json\n{"findings": [], "extra": null}\n```',
        '```json\n{"findings": [{"start_line": true}]}\n```',
    ],
)
def test_fence_does_not_extract_or_relax_json(value):
    with pytest.raises(ModelOutputError):
        candidates(value)


@pytest.mark.parametrize(
    "change",
    [
        {"title": "\ud800"},
        {"path": "a" * 4097},
        {"severity": "P0"},
        {"side": "both"},
        {"start_line": True},
        {"end_line": 0},
        {"quote": "forged"},
    ],
)
def test_fenced_finding_retains_closed_domain_guards(change):
    value = json.dumps({"findings": [{**asdict(candidate()), **change}]})
    with pytest.raises(ModelOutputError):
        candidates(f"```json\n{value}\n```")


@pytest.mark.parametrize(
    "body",
    [
        {"decisions": []},
        {
            "decisions": [
                {"finding_id": "foreign", "verdict": "supported", "reason": "Yes"}
            ]
        },
        {"decisions": [{"finding_id": "a", "verdict": "pass", "reason": "Yes"}]},
        {
            "decisions": [
                {"finding_id": "a", "verdict": "supported", "reason": "\ud800"}
            ]
        },
    ],
)
def test_fenced_review_retains_identity_coverage_and_enum_guards(body):
    with pytest.raises(ModelOutputError):
        decisions(f"```json\n{json.dumps(body)}\n```", {"a"})

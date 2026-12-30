import pytest

from serafima_plugin_api import ConfigError
from serafima_plugin_sdk import (
    validate_collect_output,
    validate_handoff,
    validate_turn_state,
)


def test_turn_states_enum():
    for state in (
        "queued",
        "running",
        "answered",
        "failed",
        "cancelled",
        "interrupted",
    ):
        assert validate_turn_state(state, "state") == state
    for state in ("pending", "done", "", 5, True):
        with pytest.raises(ConfigError, match="state должен быть одним из"):
            validate_turn_state(state, "state")


def test_handoffs_enum():
    for handoff in ("none", "pending", "offering", "accepted", "rejected", "unknown"):
        assert validate_handoff(handoff, "handoff") == handoff
    for handoff in ("queued", "open", "", 5):
        with pytest.raises(ConfigError, match="handoff должен быть одним из"):
            validate_handoff(handoff, "handoff")


def test_collect_output_accepted():
    payload = {
        "blocks": [{"source_ref": "fixture:assistant-release-rule", "text": "правило"}]
    }
    assert validate_collect_output(payload, "output") == payload


def test_collect_output_rejects_bad_blocks():
    with pytest.raises(ConfigError, match="blocks должен быть массивом"):
        validate_collect_output({"blocks": {}}, "output")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_collect_output(
            {"blocks": [{"source_ref": "s", "text": "t", "extra": 1}]}, "output"
        )
    with pytest.raises(ConfigError, match="source_ref"):
        validate_collect_output(
            {"blocks": [{"source_ref": " ", "text": "t"}]}, "output"
        )
    with pytest.raises(ConfigError, match="text"):
        validate_collect_output({"blocks": [{"source_ref": "s", "text": ""}]}, "output")
    with pytest.raises(ConfigError, match="должен быть объектом"):
        validate_collect_output({"blocks": ["блок"]}, "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_collect_output({"blocks": [{"source_ref": "s"}]}, "output")

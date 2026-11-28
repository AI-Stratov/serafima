import pytest

from serafima_plugin_api import ConfigError
from serafima_plugin_sdk.contracts.assistant_sc import validate_sc_submit_input
from serafima_plugin_sdk.contracts.assistant_models import (
    validate_model_ref,
    validate_model_submit,
)
from serafima_plugin_sdk.contracts.text import validate_text_request
from serafima_plugin_sdk.contracts.text_v3 import validate_text_v3_request


def test_model_choice_is_explicit_in_new_admission_and_refused_by_legacy_contract():
    model = {"model_id": "x", "catalog_revision": "catalog-1"}
    legacy = {
        "conversation_id": "a",
        "input_id": "i1",
        "text": "text",
        "source_ref": "fixture:a:i1",
        "reply_to": {"route": "fixture", "destination": "owner"},
        "mode": "queued",
    }
    assert validate_sc_submit_input(legacy, "input") == legacy
    assert validate_model_submit({**legacy, "model_ref": model})["model_ref"] == model
    with pytest.raises(ConfigError):
        validate_sc_submit_input({**legacy, "model_ref": model}, "input")
    with pytest.raises(ConfigError):
        validate_model_ref({**model, "endpoint": "https://foreign.invalid"})


def test_new_text_protocol_preserves_legacy_intents_and_rejects_untrusted_choice_fields():
    legacy = {
        "request_id": "request",
        "op": "submit",
        "conversation_id": "a",
        "input_id": "i1",
        "text": "text",
        "mode": "queued",
    }
    modeled = {
        **legacy,
        "model_ref": {"model_id": "x", "catalog_revision": "catalog-1"},
    }
    assert validate_text_v3_request(legacy) == legacy
    assert validate_text_v3_request(modeled) == modeled
    with pytest.raises(ConfigError):
        validate_text_request(modeled, "input")
    with pytest.raises(ConfigError):
        validate_text_v3_request({**modeled, "credential_env": "UNTRUSTED"})

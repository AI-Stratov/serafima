"""Chat-model aware text transport preserving legacy mutation bytes."""

from typing import cast

from serafima_plugin_api import JsonObject

from .assistant_models import validate_model_ref
from .text import validate_text_request

TEXT_V3_PROTOCOL = "serafima.text.v3"


def validate_text_v3_request(value: object, where: str = "input") -> JsonObject:
    if isinstance(value, dict) and value.get("op") == "submit" and "model_ref" in value:
        validate_model_ref(value["model_ref"], f"{where}.model_ref")
        validate_text_request(
            {key: item for key, item in value.items() if key != "model_ref"}, where
        )
        return cast(JsonObject, value)
    return validate_text_request(value, where)

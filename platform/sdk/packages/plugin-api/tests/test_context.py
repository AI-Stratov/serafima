import dataclasses
from typing import Any, cast

import pytest

from serafima_plugin_api import CallContext, JsonObject, canonical_json, json_copy


def test_canonical_json_sorts_and_compacts() -> None:
    assert canonical_json({"b": 1, "a": [1, 2]}) == '{"a":[1,2],"b":1}'
    assert canonical_json({"s": "значение"}) == '{"s":"значение"}'


def test_json_copy_is_independent_of_input() -> None:
    inner: dict[str, Any] = {"k": [1, 2]}
    payload: dict[str, Any] = {"a": inner}
    copied: dict[str, Any] = json_copy(payload)
    inner["k"].append(3)
    payload["a"] = None
    assert copied == {"a": {"k": [1, 2]}}


def test_mutating_copy_does_not_touch_source() -> None:
    payload: dict[str, Any] = {"a": [1]}
    copied: dict[str, Any] = json_copy(payload)
    copied["a"].append(2)
    assert payload == {"a": [1]}


def test_canonical_json_uses_input_snapshot() -> None:
    inner: dict[str, Any] = {"k": [1, 2]}
    payload: dict[str, Any] = {"a": inner}
    first = canonical_json(payload)
    inner["k"].append(3)
    assert first == '{"a":{"k":[1,2]}}'


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_rejected(bad: float) -> None:
    with pytest.raises(ValueError):
        canonical_json({"x": bad})


def test_bytes_object_and_non_string_keys_rejected() -> None:
    for bad in ({"x": b"raw"}, {"x": object()}, {1: "a"}, [1, 2]):
        with pytest.raises(ValueError):
            json_copy(cast(JsonObject, bad))


def test_call_context_frozen() -> None:
    context = CallContext(run_id="r", call_id="c", parent_call_id=None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        context.run_id = "other"  # type: ignore[misc]

"""Configured chat-model choices and immutable scoped admission."""

from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError, JsonObject

from . import _exact_keys
from .assistant_sc import (
    _id,
    _nonempty,
    validate_admission_receipt,
    validate_sc_submit_input,
)


def validate_model_ref(value: object, where: str = "model_ref") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"model_id", "catalog_revision"}, where)
    _id(value["model_id"], f"{where}.model_id")
    _nonempty(value["catalog_revision"], f"{where}.catalog_revision")
    return cast(JsonObject, value)


def validate_models_read(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id"}, where)
    if value["conversation_id"] is not None:
        _id(value["conversation_id"], f"{where}.conversation_id")
    return cast(JsonObject, value)


def validate_models_select(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"request_id", "expected_resource_revision", "conversation_id", "model_ref"},
        where,
    )
    _nonempty(value["request_id"], f"{where}.request_id")
    _nonempty(
        value["expected_resource_revision"], f"{where}.expected_resource_revision"
    )
    validate_models_read({"conversation_id": value["conversation_id"]}, where)
    validate_model_ref(value["model_ref"], f"{where}.model_ref")
    return cast(JsonObject, value)


def validate_model_state(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "provider_instance_id",
            "resource_revision",
            "catalog_revision",
            "models",
            "default_model_id",
            "conversation_model_id",
            "last_model_id",
        },
        where,
    )
    _id(value["provider_instance_id"], f"{where}.provider_instance_id")
    for name in ("resource_revision", "catalog_revision"):
        _nonempty(value[name], f"{where}.{name}")
    models = value["models"]
    if not isinstance(models, list) or len(models) > 64:
        raise ConfigError(f"{where}.models должен быть ограниченным списком")
    ids = set()
    for index, model in enumerate(models):
        path = f"{where}.models[{index}]"
        if not isinstance(model, dict):
            raise ConfigError(f"{path} должен быть объектом")
        _exact_keys(
            model, {"model_id", "label", "available", "unavailable_reason"}, path
        )
        _id(model["model_id"], f"{path}.model_id")
        _nonempty(model["label"], f"{path}.label")
        if model["model_id"] in ids or type(model["available"]) is not bool:
            raise ConfigError(f"{path} содержит повтор или неверную доступность")
        ids.add(model["model_id"])
        if model["available"]:
            if model["unavailable_reason"] is not None:
                raise ConfigError(
                    f"{path} содержит причину недоступности доступной модели"
                )
        else:
            _nonempty(model["unavailable_reason"], f"{path}.unavailable_reason")
    for name in ("default_model_id", "conversation_model_id", "last_model_id"):
        if value[name] is not None:
            _id(value[name], f"{where}.{name}")
    if value["default_model_id"] is not None and value["default_model_id"] not in ids:
        raise ConfigError(f"{where}.default_model_id отсутствует в каталоге")
    return cast(JsonObject, value)


def validate_model_submit(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict) or "model_ref" not in value:
        raise ConfigError(f"{where}.model_ref обязателен")
    validate_model_ref(value["model_ref"], f"{where}.model_ref")
    validate_sc_submit_input(
        {key: item for key, item in value.items() if key != "model_ref"}, where
    )
    return cast(JsonObject, value)


def validate_model_admission(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict) or "model_ref" not in value:
        raise ConfigError(f"{where}.model_ref обязателен")
    validate_model_ref(value["model_ref"], f"{where}.model_ref")
    validate_admission_receipt(
        {key: item for key, item in value.items() if key != "model_ref"}, where
    )
    return cast(JsonObject, value)

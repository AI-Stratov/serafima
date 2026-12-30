"""Input and response boundaries for automatically published connection forms."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.contracts.cabinet import CabinetViewContribution

type Operation = Literal["command", "query"]
type Fields = dict[str, frozenset[str]]


def _form_fields(view: CabinetViewContribution) -> Fields | None:
    if view.query.input_schema.get("required"):
        return None
    fields: Fields = {}
    for item in view.fields:
        if item.id == view.revision_field or item.id in fields:
            return None
        if item.type == "text":
            fields[item.id] = frozenset()
        elif item.type == "select" and item.options:
            choices = frozenset(option.value for option in item.options)
            if len(choices) != len(item.options):
                return None
            fields[item.id] = choices
        else:
            return None
    if len({action.id for action in view.actions}) != len(view.actions):
        return None
    for action in view.actions:
        names = set(action.input_fields)
        if len(names) != len(action.input_fields) or not names <= fields.keys():
            return None
    return fields


def _matches(fields: Fields, values: JsonObject) -> bool:
    return fields.keys() == values.keys() and all(
        isinstance(value, str) and (not fields[name] or value in fields[name])
        for name, value in values.items()
    )


def _invalid_response() -> ServiceError:
    return ServiceError(
        "bad_response", "Сервис вернул неверный результат для формы подключения.", {}
    )


@dataclass
class ConnectionForms:
    reads: dict[str, set[str]] = field(default_factory=dict)
    commands: dict[str, list[Fields]] = field(default_factory=dict)
    lookups: dict[str, set[str]] = field(default_factory=dict)

    def add(self, view: CabinetViewContribution) -> bool:
        fields = _form_fields(view)
        if fields is None:
            return False
        self.reads.setdefault(view.query.id, set()).update(
            (*fields, view.revision_field)
        )
        for action in view.actions:
            self.commands.setdefault(action.command_ref.local_id, []).append(
                {name: fields[name] for name in action.input_fields}
            )
        return True

    def check_input(self, operation: Operation, name: str, values: JsonObject) -> None:
        if operation == "command" and name in self.commands:
            valid = any(_matches(fields, values) for fields in self.commands[name])
        elif operation == "query" and name in self.reads:
            valid = not values
        elif operation == "query" and name in self.lookups:
            valid = values.keys() == {"request_id"} and isinstance(
                values["request_id"], str
            )
        else:
            return
        if not valid:
            raise ServiceError(
                "bad_request", "Поля запроса не соответствуют форме подключения.", {}
            )

    def public_result(
        self, operation: Operation, name: str, envelope: JsonObject, result: object
    ) -> JsonObject:
        if not isinstance(result, dict):
            raise _invalid_response()
        values = envelope["input"]
        if not isinstance(values, dict):
            raise _invalid_response()
        if operation == "command":
            receipt = self._receipt(result, {name}, envelope["request_id"])
            if receipt["input"] != values:
                raise _invalid_response()
            return receipt
        if name in self.reads:
            visible = self.reads[name]
            if not all(isinstance(result.get(key), str) for key in visible):
                raise _invalid_response()
            return {key: result[key] for key in visible}
        if result.get("status") == "not_recorded":
            return {"status": "not_recorded"}
        if result.get("status") != "done" or name not in self.lookups:
            raise _invalid_response()
        receipt = self._receipt(
            result.get("receipt"), self.lookups[name], values["request_id"]
        )
        return {"status": "done", "receipt": receipt}

    def _receipt(
        self, raw: object, commands: set[str], request_id: object
    ) -> JsonObject:
        if not isinstance(raw, dict):
            raise _invalid_response()
        command = raw.get("command_id")
        values = raw.get("input")
        if (
            not isinstance(command, str)
            or command not in commands
            or raw.get("request_id") != request_id
        ):
            raise ServiceError(
                "unavailable", "Для этого действия нет доступного результата.", {}
            )
        if not isinstance(values, dict) or not any(
            _matches(fields, values) for fields in self.commands[command]
        ):
            raise _invalid_response()
        result = raw.get("result")
        if not isinstance(result, dict) or not isinstance(raw.get("changed"), bool):
            raise _invalid_response()
        keys = ("before_revision", "resource_revision")
        if any(
            key not in raw or not isinstance(raw[key], (str, type(None)))
            for key in keys
        ):
            raise _invalid_response()
        visible = {key: value for key, value in result.items() if key in values}
        if not all(isinstance(value, str) for value in visible.values()):
            raise _invalid_response()
        return {
            key: raw[key]
            for key in (
                "request_id",
                "command_id",
                "input",
                "before_revision",
                "resource_revision",
                "changed",
            )
        } | {"result": visible}

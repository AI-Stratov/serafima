from __future__ import annotations

from .context import JsonObject, json_copy


class ConfigError(Exception):
    pass


class ServiceError(Exception):
    def __init__(self, code: str, message: str, details: JsonObject) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = json_copy(details)

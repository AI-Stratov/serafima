"""Assistant-owned model preferences and frozen turn routes."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Callable, cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import sqlite_recovery_copy
from serafima_plugin_sdk.contracts.assistant_models import (
    validate_model_admission,
    validate_model_state,
    validate_model_submit,
    validate_models_select,
)

from .change_store import ChangeConversationStore
from .directory import check_authority, validate_existing_file
from .model_schema import MODEL_TABLES
from .store import StoreError, _immediate_transaction, _sc_request


def digest(value: JsonObject) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


class ModelConversationStore(ChangeConversationStore):
    def _preflight_directory(self, state_dir: Path) -> None:
        path = state_dir / "conversation.sqlite3"
        validate_existing_file(path)
        with sqlite_recovery_copy(path) as connection:
            connection.row_factory = sqlite3.Row
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (5, 6, 7):
                raise StoreError("Требуется подготовить хранилище разговоров")
            probe = ModelConversationStore.__new__(ModelConversationStore)
            probe.__dict__.update(self.__dict__)
            probe._conn = connection
            check_authority(connection, cast(JsonObject, self.directory_authority))
            probe._validate(version)

    def _init_schema(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version in (5, 6):
            super()._init_schema()
            with _immediate_transaction(self._conn) as connection:
                for statement in MODEL_TABLES:
                    connection.execute(statement)
                connection.execute("INSERT INTO model_preferences VALUES(1,0,NULL)")
                connection.execute("PRAGMA user_version=7")
        elif version != 7:
            raise StoreError("Профиль не поддерживает эту версию разговоров")
        self._check_binding(self._conn)

    def _validate(self, version: int | None = None) -> None:
        version = (
            self._conn.execute("PRAGMA user_version").fetchone()[0]
            if version is None
            else version
        )
        super()._validate(version)
        if version != 7:
            return
        rows = self._conn.execute(
            "SELECT revision,last_model_id FROM model_preferences WHERE singleton=1"
        ).fetchall()
        if len(rows) != 1 or type(rows[0][0]) is not int or rows[0][0] < 0:
            raise StoreError("Настройки модели повреждены")
        for row in self._conn.execute("SELECT turn_id FROM turn_models"):
            self.model_route(row[0])
        for row in self._conn.execute(
            "SELECT request_id,request_json,receipt_json FROM model_commands"
        ):
            try:
                request = validate_models_select(json.loads(row["request_json"]))
                receipt = json.loads(row["receipt_json"])
                validate_model_state(receipt["result"])
                if (
                    row["request_id"] != request["request_id"]
                    or receipt["request_id"] != request["request_id"]
                    or receipt["input"]
                    != {
                        key: item
                        for key, item in request.items()
                        if key not in ("request_id", "expected_resource_revision")
                    }
                    or receipt["before_revision"]
                    != request["expected_resource_revision"]
                    or receipt["result"]["provider_instance_id"]
                    != self.provider_instance_id
                    or canonical_json(request) != row["request_json"]
                    or canonical_json(receipt) != row["receipt_json"]
                ):
                    raise ValueError("model receipt differs")
            except (ValueError, TypeError, KeyError) as error:
                raise StoreError("Подтверждение выбора модели повреждено") from error

    def _check_user_request(self, row: sqlite3.Row) -> None:
        request = _sc_request(row["turn_id"], row["request_json"])
        if "model_ref" not in request:
            super()._check_user_request(row)
            return
        try:
            validate_model_submit(request)
            if (
                request["input_id"] != row["input_id"]
                or request["conversation_id"] != row["conversation_id"]
            ):
                raise ValueError("model request differs")
            route = self.model_route(row["turn_id"])
            if route is None:
                raise ValueError("model route missing")
        except (ValueError, TypeError, KeyError) as error:
            raise StoreError("Выбор модели хода повреждён") from error

    def preferences(
        self, conversation_id: str | None
    ) -> tuple[str, str | None, str | None]:
        if conversation_id is not None and not self.conversation_exists(
            conversation_id
        ):
            raise ServiceError("conversation_not_found", "Разговор не найден", {})
        revision, last = self._conn.execute(
            "SELECT revision,last_model_id FROM model_preferences WHERE singleton=1"
        ).fetchone()
        current = (
            self._conn.execute(
                "SELECT model_id FROM conversation_models WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
            if conversation_id is not None
            else None
        )
        return f"model-{revision}", current[0] if current else None, last

    def select_model(
        self,
        request: JsonObject,
        state: Callable[[str | None], JsonObject],
        resolve: Callable[[JsonObject], JsonObject],
    ) -> JsonObject:
        with _immediate_transaction(self._conn) as connection:
            raw = canonical_json(request)
            saved = connection.execute(
                "SELECT request_json,receipt_json FROM model_commands WHERE request_id=?",
                (request["request_id"],),
            ).fetchone()
            if saved is not None:
                if saved[0] != raw:
                    raise ServiceError(
                        "request_conflict",
                        "Ключ выбора модели использован с другими параметрами",
                        {},
                    )
                return cast(JsonObject, json.loads(saved[1]))
            conversation_id = cast(str | None, request["conversation_id"])
            revision, current, last = self.preferences(conversation_id)
            if revision != request["expected_resource_revision"]:
                raise ServiceError(
                    "stale_revision", "Выбор модели уже изменился. Обновите список", {}
                )
            resolve(cast(JsonObject, request["model_ref"]))
            model_id = cast(str, cast(JsonObject, request["model_ref"])["model_id"])
            changed = last != model_id or (
                conversation_id is not None and current != model_id
            )
            if changed:
                connection.execute(
                    "UPDATE model_preferences SET revision=revision+1,last_model_id=? WHERE singleton=1",
                    (model_id,),
                )
                if conversation_id is not None:
                    connection.execute(
                        "INSERT INTO conversation_models VALUES(?,?) ON CONFLICT(conversation_id) DO UPDATE SET model_id=excluded.model_id",
                        (conversation_id, model_id),
                    )
            output = state(conversation_id)
            receipt: JsonObject = {
                "request_id": request["request_id"],
                "command_id": "model_select",
                "input": {
                    "conversation_id": conversation_id,
                    "model_ref": request["model_ref"],
                },
                "before_revision": revision,
                "resource_revision": output["resource_revision"],
                "changed": changed,
                "result": output,
            }
            connection.execute(
                "INSERT INTO model_commands VALUES(?,?,?)",
                (request["request_id"], raw, canonical_json(receipt)),
            )
            return receipt

    def model_request(self, request_id: str) -> JsonObject:
        row = self._conn.execute(
            "SELECT receipt_json FROM model_commands WHERE request_id=?", (request_id,)
        ).fetchone()
        return (
            {"status": "not_recorded"}
            if row is None
            else {"status": "done", "receipt": json.loads(row[0])}
        )

    def admit_model(
        self, request: JsonObject, resolve: Callable[[JsonObject], JsonObject]
    ) -> JsonObject:
        with _immediate_transaction(self._conn) as connection:
            existing = connection.execute(
                "SELECT turn_id,request_sha256 FROM turns WHERE conversation_id=? AND input_id=?",
                (request["conversation_id"], request["input_id"]),
            ).fetchone()
            if existing is not None:
                if existing["request_sha256"] != digest(request):
                    raise ServiceError(
                        "input_id_conflict",
                        "Сообщение уже принято с другими параметрами",
                        {},
                    )
                saved = connection.execute(
                    "SELECT receipt_json FROM turn_models WHERE turn_id=?",
                    (existing["turn_id"],),
                ).fetchone()
                if saved is None:
                    raise StoreError("Принятый ход не содержит выбора модели")
                return validate_model_admission(json.loads(saved[0]))
            route = resolve(cast(JsonObject, request["model_ref"]))
            receipt = {**self._admit(request), "model_ref": request["model_ref"]}
            connection.execute(
                "INSERT INTO turn_models VALUES(?,?,?,?)",
                (
                    receipt["turn_id"],
                    canonical_json(route),
                    digest(route),
                    canonical_json(receipt),
                ),
            )
            inserted = connection.execute(
                "INSERT OR IGNORE INTO conversation_models VALUES(?,?)",
                (
                    request["conversation_id"],
                    cast(JsonObject, request["model_ref"])["model_id"],
                ),
            )
            if inserted.rowcount:
                connection.execute(
                    "UPDATE model_preferences SET revision=revision+1 WHERE singleton=1"
                )
            return validate_model_admission(receipt)

    def model_route(self, turn_id: str) -> JsonObject | None:
        row = self._conn.execute(
            "SELECT * FROM turn_models WHERE turn_id=?", (turn_id,)
        ).fetchone()
        if row is None:
            return None
        try:
            route = json.loads(row["route_json"])
            receipt = validate_model_admission(json.loads(row["receipt_json"]))
            turn = self._conn.execute(
                "SELECT request_json FROM turns WHERE turn_id=?", (turn_id,)
            ).fetchone()
            if (
                turn is None
                or not isinstance(route, dict)
                or set(route)
                != {
                    "model_id",
                    "agent_binding",
                    "route_revision",
                    "route_instance_ids",
                    "components",
                }
                or digest(route) != row["route_sha256"]
                or canonical_json(route) != row["route_json"]
                or receipt["turn_id"] != turn_id
                or receipt["model_ref"] != json.loads(turn[0])["model_ref"]
                or route["model_id"]
                != cast(JsonObject, receipt["model_ref"])["model_id"]
            ):
                raise ValueError("model route differs")
            return cast(JsonObject, route)
        except (ValueError, TypeError, KeyError) as error:
            raise StoreError("Сохранённый маршрут модели повреждён") from error

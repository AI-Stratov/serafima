"""Stopped model-cohort preparation and inspection through the Assistant owner."""

from contextlib import contextmanager
from pathlib import Path

from serafima_plugin_api import JsonObject
from serafima_plugin_sdk import sqlite_recovery_copy

from .change_store import _change_identity
from .directory import (
    check_authority,
    check_conversations,
    directory_lease,
    validate_existing_file,
)
from .model_store import ModelConversationStore
from .store import StoreError


@contextmanager
def _reading(
    state_dir, provider_instance_id, authority, work_provider, workspace_provider
):
    identity = _change_identity(
        provider_instance_id, authority, work_provider, workspace_provider
    )
    narrow = {
        name: identity["authority"][name]
        for name in ("scope", "scope_sha256", "assistant_generation")
    }
    path = state_dir / "conversation.sqlite3"
    validate_existing_file(path)
    with directory_lease(state_dir, create=True):
        with sqlite_recovery_copy(path) as connection:
            import sqlite3

            connection.row_factory = sqlite3.Row
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (3, 4, 5, 6, 7):
                raise StoreError("Версия разговоров не поддерживает подготовку")
            probe = ModelConversationStore.__new__(ModelConversationStore)
            probe.provider_instance_id = provider_instance_id
            probe.directory_authority = narrow
            probe.change_identity = identity
            probe._conn = connection
            if version >= 5:
                check_authority(connection, narrow)
            probe._validate(version)
            yield probe, version


def preflight_model_state(
    state_dir: Path,
    provider_instance_id: str,
    authority: JsonObject,
    *,
    work_provider: str,
    workspace_provider: str,
) -> JsonObject:
    with _reading(
        state_dir, provider_instance_id, authority, work_provider, workspace_provider
    ) as (_, version):
        return {"schema_version": version}


def prepare_model_state(
    state_dir: Path,
    provider_instance_id: str,
    authority: JsonObject,
    *,
    work_provider: str,
    workspace_provider: str,
) -> JsonObject:
    store = ModelConversationStore(
        state_dir,
        provider_instance_id,
        authority=authority,
        work_provider=work_provider,
        workspace_provider=workspace_provider,
        recover=False,
    )
    try:
        return check_conversations(store, {"conversation_refs": []})
    finally:
        store.close()


def inspect_model_state(
    state_dir: Path,
    provider_instance_id: str,
    authority: JsonObject,
    request: JsonObject,
    *,
    work_provider: str,
    workspace_provider: str,
) -> JsonObject:
    with _reading(
        state_dir, provider_instance_id, authority, work_provider, workspace_provider
    ) as (store, version):
        if version != 7:
            raise StoreError("Требуется подготовить текущую версию разговоров")
        return check_conversations(store, request)

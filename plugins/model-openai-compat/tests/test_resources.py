from __future__ import annotations

import tomllib
from importlib.resources import files
from pathlib import Path

_PACKAGE = files("serafima_model_openai_compat")


def test_contributions_declare_self_docs() -> None:
    data = tomllib.loads(
        _PACKAGE.joinpath("resources/contributions.toml").read_text("utf-8")
    )
    assert data["manifest_version"] == 1
    assert len(data["contributions"]) == 1
    entry = data["contributions"][0]
    assert entry["kind"] == "self.docs"
    assert entry["local_id"] == "usage"
    payload = entry["payload"]
    assert payload["locale"] == "ru"
    assert payload["doc_revision"] == 1
    assert payload["setting_refs"] == []
    assert payload["command_refs"] == []
    assert payload["ui_targets"] == []
    section = payload["sections"][0]
    assert section["section_id"] == "connection"
    assert section["resource"]["package"] == "serafima_model_openai_compat"
    assert section["resource"]["path"] == "resources/docs/usage.md"


def test_usage_md_present_and_mentions_credential_env() -> None:
    text = Path(str(_PACKAGE.joinpath("resources/docs/usage.md"))).read_text("utf-8")
    assert "credential_env" in text
    assert "Один HTTP attempt" in text

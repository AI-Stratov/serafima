"""Procedure skill contributions and catalog service."""

from __future__ import annotations

from collections.abc import Callable
from importlib.resources import files

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PackageIdentity,
    PluginEnv,
    ServiceError,
)

from . import (
    ROOT_PACKAGE,
    OwnedSkills,
    SkillContribution,
    assistant_owned_skills,
    owned_skills,
)

SkillLoader = Callable[[PackageIdentity], OwnedSkills]


def _parse_skill_doc(raw: str, fallback_name: str) -> tuple[str, str, str]:
    text = raw.strip()
    if not text.startswith("---\n"):
        return fallback_name, "", text
    _, _, remainder = text.partition("---\n")
    front, sep, body = remainder.partition("\n---")
    if not sep:
        return fallback_name, "", text
    name = fallback_name
    description = ""
    for line in front.splitlines():
        key, colon, val = line.partition(":")
        if not colon:
            continue
        clean_key = key.strip()
        clean_val = val.strip().strip('"').strip("'")
        if clean_key == "name" and clean_val:
            name = clean_val
        elif clean_key == "description" and clean_val:
            description = clean_val
    return name, description, body.strip()


def _validate_config(config: JsonObject) -> None:
    if not isinstance(config, dict) or config:
        raise ConfigError("Проверьте параметры процедур")


def create(config: JsonObject, env: PluginEnv) -> ProcedurePlugin:
    _validate_config(config)
    return ProcedurePlugin(env)


def create_assistant(config: JsonObject, env: PluginEnv) -> ProcedurePlugin:
    _validate_config(config)
    return ProcedurePlugin(env, skill_loader=assistant_owned_skills)


class ProcedurePlugin:
    api_version = "0.1"
    plugin_id = "serafima.procedures"
    requires: dict[str, str] = {}

    def __init__(
        self,
        env: PluginEnv,
        *,
        skill_loader: SkillLoader = owned_skills,
    ) -> None:
        skills = skill_loader(env.artifact).skills
        self.contributions: tuple[SkillContribution, ...] = skills
        self._skills_catalog: list[JsonObject] = []
        for skill in skills:
            raw = files(ROOT_PACKAGE).joinpath(skill.entry).read_text("utf-8")
            name, description, body = _parse_skill_doc(raw, skill.local_id)
            self._skills_catalog.append(
                {
                    "id": skill.local_id,
                    "name": name,
                    "description": description,
                    "body": body,
                }
            )
        self.provides = {
            "procedures.skills.v1": self.list_skills,
        }

    async def list_skills(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict) or payload:
            raise ServiceError(
                "bad_request", "Параметры для списка процедур не требуются", {}
            )
        return {"skills": [dict(item) for item in self._skills_catalog]}

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        return None

"""Canonical agent.skill contribution builders without runtime coupling."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from serafima_plugin_api import ConfigError, JsonObject, PackageIdentity, ResourceRef

from .resources import resolve_resource, validate_resource_path

SKILL_KIND = "agent.skill"
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*", flags=re.ASCII)


@dataclass(frozen=True)
class SkillContribution:
    local_id: str
    entry: str
    resources: tuple[ResourceRef, ...]

    @property
    def kind(self) -> str:
        return SKILL_KIND

    @property
    def contract_version(self) -> str:
        return "1"

    @property
    def payload(self) -> JsonObject:
        return {"entry": self.entry}

    @property
    def service_contracts(self) -> tuple[str, ...]:
        return ()

    def validate(self) -> None:
        if (
            not isinstance(self.local_id, str)
            or _ID_RE.fullmatch(self.local_id) is None
        ):
            raise ConfigError("ID навыка должен быть непустым ASCII идентификатором")
        validate_resource_path(self.entry)
        if PurePosixPath(self.entry).name != "SKILL.md" or not isinstance(
            self.resources, tuple
        ):
            raise ConfigError("Навык должен ссылаться на SKILL.md и tuple ресурсов")
        if len({ref.path for ref in self.resources}) != len(self.resources):
            raise ConfigError("Ресурс навыка объявлен повторно")
        entries = [ref for ref in self.resources if ref.path == self.entry]
        if len(entries) != 1 or entries[0].media_type != "text/markdown":
            raise ConfigError("SKILL.md отсутствует среди Markdown ресурсов навыка")


@dataclass(frozen=True)
class OwnedSkills:
    owner: PackageIdentity
    skills: tuple[SkillContribution, ...]


def build_skill(
    local_id: str, entry: str, *, owner: PackageIdentity
) -> SkillContribution:
    if not isinstance(local_id, str) or _ID_RE.fullmatch(local_id) is None:
        raise ConfigError("ID навыка должен быть непустым ASCII идентификатором")
    validate_resource_path(entry)
    if PurePosixPath(entry).name != "SKILL.md":
        raise ConfigError("Навык должен ссылаться на SKILL.md")
    ref = resolve_resource(
        {"package": owner.root_package, "path": entry, "media_type": "text/markdown"},
        owner=owner,
    )
    skill = SkillContribution(local_id, entry, (ref,))
    skill.validate()
    return skill


def load_skill_entries(
    entries: tuple[tuple[str, str], ...], owner: PackageIdentity
) -> OwnedSkills:
    return OwnedSkills(
        owner,
        tuple(build_skill(local_id, entry, owner=owner) for local_id, entry in entries),
    )

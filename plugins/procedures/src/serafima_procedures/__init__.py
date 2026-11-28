"""Procedure skills catalog without runtime hook coupling."""

from __future__ import annotations

from serafima_plugin_api import PackageIdentity, identify_package
from serafima_plugin_sdk.skills import (  # noqa: F401
    OwnedSkills,
    SkillContribution,
    build_skill,
    load_skill_entries,
)

DISTRIBUTION = "serafima-procedures"
ROOT_PACKAGE = "serafima_procedures"
ENTRIES = (
    ("repo-investigation", "resources/skills/repo-investigation/SKILL.md"),
    ("mr-review", "resources/skills/mr-review/SKILL.md"),
)
ASSISTANT_ENTRIES = (
    ("mr-review", "resources/skills/mr-review/SKILL.md"),
    ("executive-mr-triage", "resources/skills/executive-mr-triage/SKILL.md"),
    ("short-brief", "resources/skills/short-brief/SKILL.md"),
    ("mr-jira-triage", "resources/skills/mr-jira-triage/SKILL.md"),
    ("executive-pulse", "resources/skills/executive-pulse/SKILL.md"),
)


def owned_skills(owner: PackageIdentity) -> OwnedSkills:
    return load_skill_entries(ENTRIES, owner)


def assistant_owned_skills(owner: PackageIdentity) -> OwnedSkills:
    return load_skill_entries(ASSISTANT_ENTRIES, owner)


def skills() -> OwnedSkills:
    return owned_skills(identify_package(DISTRIBUTION, ROOT_PACKAGE))


def assistant_skills() -> OwnedSkills:
    return assistant_owned_skills(identify_package(DISTRIBUTION, ROOT_PACKAGE))

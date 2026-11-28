"""Procedure resources and skill catalog surface tests."""

from types import SimpleNamespace

import pytest
from serafima_plugin_api import (
    CallContext,
    ConfigError,
    ServiceError,
    identify_package,
    read_package_resource,
)
from serafima_procedures import SkillContribution, assistant_skills, skills
from serafima_procedures.plugin import create, create_assistant


def plugin(config=None):
    owner = identify_package("serafima-procedures", "serafima_procedures")
    return create({} if config is None else config, SimpleNamespace(artifact=owner))


def test_public_provider_resources_are_owned_and_readable():
    owned = skills()
    assert owned.owner.distribution == "serafima-procedures"
    assert {item.local_id for item in owned.skills} == {
        "repo-investigation",
        "mr-review",
    }
    for item in owned.skills:
        item.validate()
        assert item.entry in {ref.path for ref in item.resources}
        content = b"\n".join(
            read_package_resource(ref, owned.owner) for ref in item.resources
        )
        assert b"name: " + item.local_id.encode() in content


@pytest.mark.asyncio
async def test_default_procedures_expose_skills_without_hooks():
    instance = plugin()
    assert set(instance.provides) == {"procedures.skills.v1"}
    assert all(isinstance(item, SkillContribution) for item in instance.contributions)
    assert {item.local_id for item in instance.contributions} == {
        "repo-investigation",
        "mr-review",
    }
    listed = await instance.provides["procedures.skills.v1"](
        {}, CallContext("run", "call", None)
    )
    assert {row["id"] for row in listed["skills"]} == {
        "repo-investigation",
        "mr-review",
    }
    with pytest.raises(ServiceError) as bad:
        await instance.provides["procedures.skills.v1"](
            {"extra": True}, CallContext("run", "call", None)
        )
    assert bad.value.code == "bad_request"


@pytest.mark.parametrize(
    "config",
    [
        None,
        [],
        {"unknown": True},
        {"allowed_tools": ["read_file"]},
    ],
)
def test_invalid_configuration_is_rejected_before_resource_loading(config):
    with pytest.raises(ConfigError):
        create(config, SimpleNamespace())
    with pytest.raises(ConfigError):
        create_assistant(config, SimpleNamespace())


@pytest.mark.asyncio
async def test_assistant_procedures_expose_executive_and_brief_skills():
    owned = assistant_skills()
    assert {item.local_id for item in owned.skills} == {
        "mr-review",
        "executive-mr-triage",
        "short-brief",
        "mr-jira-triage",
        "executive-pulse",
    }
    for item in owned.skills:
        item.validate()
        content = b"\n".join(
            read_package_resource(ref, owned.owner) for ref in item.resources
        )
        assert b"name: " + item.local_id.encode() in content

    owner = identify_package("serafima-procedures", "serafima_procedures")
    instance = create_assistant({}, SimpleNamespace(artifact=owner))
    assert set(instance.provides) == {"procedures.skills.v1"}
    assert all(
        isinstance(contrib, SkillContribution) for contrib in instance.contributions
    )
    skill_ids = {contrib.local_id for contrib in instance.contributions}
    assert skill_ids == {
        "mr-review",
        "executive-mr-triage",
        "short-brief",
        "mr-jira-triage",
        "executive-pulse",
    }
    listed = await instance.provides["procedures.skills.v1"](
        {}, CallContext("run", "call", None)
    )
    assert {row["id"] for row in listed["skills"]} == skill_ids

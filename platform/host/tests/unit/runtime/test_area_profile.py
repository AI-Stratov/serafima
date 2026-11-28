from __future__ import annotations

import copy

import pytest
from serafima_plugin_api import ConfigError

from infrastructure.runtime.profile import build_profile


def raw_profile():
    return {
        "profile_version": 1,
        "plugins": [
            {
                "id": name,
                "distribution": "example-plugin",
                "factory": "example.plugin:create",
                "config": {},
                "bindings": {},
            }
            for name in ("chat", "work", "shared")
        ],
        "failure_areas": {
            "primary_area_id": "main",
            "areas": [
                {
                    "area_id": "main",
                    "instance_ids": ["chat", "shared"],
                    "critical_instance_ids": ["chat"],
                },
                {
                    "area_id": "works",
                    "instance_ids": ["work"],
                    "critical_instance_ids": ["work"],
                },
            ],
        },
    }


def test_explicit_area_policy_roundtrips_without_changing_legacy_profile():
    raw = raw_profile()
    profile = build_profile(raw)
    assert profile.to_json()["failure_areas"] == raw["failure_areas"]
    assert profile.failure_areas.primary_area_id == "main"
    legacy = copy.deepcopy(raw)
    del legacy["failure_areas"]
    old = build_profile(legacy)
    assert old.failure_areas is None
    assert "failure_areas" not in old.to_json()


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.update(primary_area_id="foreign"),
        lambda p: p.update(extra=True),
        lambda p: p["areas"].append(copy.deepcopy(p["areas"][0])),
        lambda p: p["areas"][1].update(area_id="main"),
        lambda p: p["areas"][0].update(instance_ids=["chat"]),
        lambda p: p["areas"][0]["instance_ids"].append("work"),
        lambda p: p["areas"][1]["instance_ids"].append("foreign"),
        lambda p: p["areas"][1].update(critical_instance_ids=[]),
        lambda p: p["areas"][1].update(critical_instance_ids=["shared"]),
        lambda p: p["areas"][1].update(critical_instance_ids=[True]),
        lambda p: p["areas"][0].update(area_id="not/valid"),
        lambda p: p["areas"][0]["instance_ids"].append("chat"),
    ],
)
def test_area_policy_rejects_ambiguous_or_foreign_ownership(mutation):
    raw = raw_profile()
    mutation(raw["failure_areas"])
    with pytest.raises(ConfigError):
        build_profile(raw)

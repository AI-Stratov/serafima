from __future__ import annotations

from dataclasses import dataclass

from serafima_plugin_api import ConfigError, ResourceRef
from serafima_plugin_api.context import JsonObject

from . import (
    COMMAND_KIND,
    CONTRACT_VERSION,
    SETTINGS_SCHEMA_KIND,
    ContributionRef,
    _exact_keys,
    _integer,
    _string,
    _string_list,
    parse_contribution_ref,
)

KIND = "self.docs"

_PAYLOAD_KEYS = {
    "doc_id",
    "doc_revision",
    "locale",
    "title",
    "summary",
    "tags",
    "sections",
    "setting_refs",
    "command_refs",
    "ui_targets",
}

_SECTION_KEYS = {"section_id", "title", "order", "resource"}
_TARGET_KEYS = {"view_id", "field_id"}


@dataclass(frozen=True)
class DocsSection:
    section_id: str
    title: str
    order: int
    resource: JsonObject


@dataclass(frozen=True)
class UiTarget:
    view_id: str
    field_id: str


@dataclass(frozen=True)
class SelfDocsContribution:
    local_id: str
    kind: str
    contract_version: str
    payload: JsonObject
    doc_id: str
    doc_revision: int
    locale: str
    title: str
    summary: str
    tags: tuple[str, ...]
    sections: tuple[DocsSection, ...]
    setting_refs: tuple[ContributionRef, ...]
    command_refs: tuple[ContributionRef, ...]
    ui_targets: tuple[UiTarget, ...]
    resources: tuple[ResourceRef, ...] = ()
    service_contracts: tuple[str, ...] = ()

    def validate(self) -> None:
        parse_docs(self.local_id, self.payload)

    @property
    def declared_resources(self) -> tuple[JsonObject, ...]:
        return tuple(section.resource for section in self.sections)


def _parse_ref_list(
    value: object, where: str, expected_kind: str
) -> tuple[ContributionRef, ...]:
    if not isinstance(value, list):
        raise ConfigError(f"{where} должен быть массивом")
    refs = []
    for index, item in enumerate(value):
        ref = parse_contribution_ref(item, f"{where}[{index}]")
        if ref.kind != expected_kind:
            raise ConfigError(f"{where}[{index}].kind должен быть {expected_kind}")
        refs.append(ref)
    return tuple(refs)


def _parse_target(value: object, where: str) -> UiTarget:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, _TARGET_KEYS, where)
    return UiTarget(
        view_id=_string(value["view_id"], f"{where}.view_id"),
        field_id=_string(value["field_id"], f"{where}.field_id"),
    )


def parse_docs(local_id: str, payload: object) -> SelfDocsContribution:
    if not isinstance(payload, dict):
        raise ConfigError("payload вклада self.docs должен быть объектом")
    _exact_keys(payload, _PAYLOAD_KEYS, "self.docs")
    sections = payload["sections"]
    if not isinstance(sections, list):
        raise ConfigError("sections должен быть массивом")
    parsed_sections = []
    for index, section in enumerate(sections):
        section_where = f"sections[{index}]"
        if not isinstance(section, dict):
            raise ConfigError(f"{section_where} должен быть объектом")
        _exact_keys(section, _SECTION_KEYS, section_where)
        parsed_sections.append(
            DocsSection(
                section_id=_string(
                    section["section_id"], f"{section_where}.section_id"
                ),
                title=_string(section["title"], f"{section_where}.title"),
                order=_integer(section["order"], f"{section_where}.order"),
                resource=section["resource"],
            )
        )
    targets = payload["ui_targets"]
    if not isinstance(targets, list):
        raise ConfigError("ui_targets должен быть массивом")
    return SelfDocsContribution(
        local_id=local_id,
        kind=KIND,
        contract_version=CONTRACT_VERSION,
        payload=payload,
        doc_id=_string(payload["doc_id"], "doc_id"),
        doc_revision=_integer(payload["doc_revision"], "doc_revision"),
        locale=_string(payload["locale"], "locale"),
        title=_string(payload["title"], "title"),
        summary=_string(payload["summary"], "summary"),
        tags=tuple(_string_list(payload["tags"], "tags")),
        sections=tuple(parsed_sections),
        setting_refs=_parse_ref_list(
            payload["setting_refs"], "setting_refs", SETTINGS_SCHEMA_KIND
        ),
        command_refs=_parse_ref_list(
            payload["command_refs"], "command_refs", COMMAND_KIND
        ),
        ui_targets=tuple(
            _parse_target(item, f"ui_targets[{index}]")
            for index, item in enumerate(targets)
        ),
    )

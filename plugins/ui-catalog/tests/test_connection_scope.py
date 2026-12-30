"""Access to opted-in connector forms."""

from copy import deepcopy

import pytest

from harness_env import TestEnv as CatalogEnv
from harness_env import formatter_instance
from serafima_ui_catalog.plugin import create


def _form(instance: dict, field_type: str, group: str, renderer: str) -> dict:
    command = instance["contributions"][0]
    contract = command["payload"]["request_query"]["service"]["contract"]
    return {
        "kind": "cabinet.view",
        "local_id": "account",
        "contract_version": "v0",
        "payload": {
            "title": "Рабочая область",
            "group": group,
            "order": 1,
            "renderer": renderer,
            "revision_field": "resource_revision",
            "query": {
                "id": "read_form",
                "service": {"contract": contract},
                "input_schema": {
                    "type": "object",
                    "properties": {"include_details": {"type": "boolean"}},
                    "required": [],
                    "additionalProperties": False,
                },
            },
            "fields": [
                {
                    "id": "case",
                    "label": "Регистр",
                    "type": field_type,
                    "setting_ref": {"kind": "settings.schema", "local_id": "case"},
                    "options": [],
                }
            ],
            "actions": [
                {
                    "id": "save",
                    "title": "Сохранить",
                    "command_ref": {"kind": "command", "local_id": "set_case"},
                    "input_fields": ["case"],
                }
            ],
        },
        "resources": [],
        "service_contracts": [contract],
        "services": {contract: command["services"][contract]},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field_type", "group", "renderer", "enabled"),
    [
        ("text", "extensions", "form.v0", True),
        ("password", "connections", "form.v0", True),
        ("text", "connections", "custom.v1", True),
        ("text", "connections", "form.v0", False),
    ],
)
async def test_discovery_requires_an_ordinary_opted_in_form(
    tmp_path, field_type, group, renderer, enabled
) -> None:
    instance = formatter_instance()
    instance["contributions"].append(_form(instance, field_type, group, renderer))
    plugin = create(
        {"instance_ids": [], "discover_connections": enabled},
        CatalogEnv(tmp_path, [instance]),
    )
    assert (await plugin.provides["ui.catalog.read.v1"]({}, None))["instance_ids"] == []


@pytest.mark.asyncio
async def test_direct_requests_cannot_add_optional_fields_outside_form(
    tmp_path,
) -> None:
    instance = formatter_instance()
    command = instance["contributions"][0]
    definition = command["payload"]["input_schema"]
    definition["properties"]["internal"] = {"type": "string"}
    definition["required"] = []
    view = _form(instance, "text", "connections", "form.v0")
    instance["contributions"].append(view)
    sibling = deepcopy(view)
    sibling["local_id"] = "other_account"
    sibling["payload"]["query"]["id"] = "other_read"
    sibling["payload"]["fields"][0]["id"] = "internal"
    sibling["payload"]["actions"][0]["input_fields"] = ["internal"]
    instance["contributions"].append(sibling)
    plugin = create(
        {"instance_ids": [], "discover_connections": True},
        CatalogEnv(tmp_path, [instance]),
    )
    catalog = await plugin.provides["ui.catalog.read.v1"]({}, None)
    assert [row["local_id"] for row in catalog["k_catalog"]["views"]] == [
        "account",
        "other_account",
    ]
    assert [row["local_id"] for row in catalog["k_catalog"]["commands"]] == ["set_case"]
    common = {
        "request_id": "change",
        "host_epoch": catalog["host_epoch"],
        "catalog_revision": catalog["catalog_revision"],
        "instance_id": "formatter",
    }
    change = {**common, "command_id": "set_case", "expected_resource_revision": "res-1"}
    invoke = plugin.provides["ui.catalog.command.v1"]
    allowed = await invoke({**change, "input": {"case": "upper"}}, None)
    assert allowed["error"]["code"] == "not_found"
    allowed_sibling = await invoke({**change, "input": {"internal": "own"}}, None)
    assert allowed_sibling["error"]["code"] == "not_found"
    refused = await invoke(
        {**change, "input": {"case": "upper", "internal": "own"}}, None
    )
    assert refused["error"]["code"] == "bad_request"
    query = plugin.provides["ui.catalog.query.v1"]
    for query_id, fields in (
        ("read_form", {"include_details": True}),
        ("request", {"request_id": "change", "include_details": True}),
    ):
        refused = await query({**common, "query_id": query_id, "input": fields}, None)
        assert refused["error"]["code"] == "bad_request"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "malformed",
    ["empty_options", "duplicate_options", "duplicate_action_field", "duplicate_field"],
)
async def test_invalid_form_has_no_discovery_grant(tmp_path, malformed) -> None:
    instance = formatter_instance()
    form = _form(instance, "select", "connections", "form.v0")
    field = form["payload"]["fields"][0]
    if malformed != "empty_options":
        field["options"] = [{"label": "Верхний", "value": "upper"}]
    if malformed == "duplicate_options":
        field["options"] *= 2
    elif malformed == "duplicate_action_field":
        form["payload"]["actions"][0]["input_fields"] *= 2
    elif malformed == "duplicate_field":
        form["payload"]["fields"] *= 2
    instance["contributions"].append(form)
    plugin = create(
        {"instance_ids": [], "discover_connections": True},
        CatalogEnv(tmp_path, [instance]),
    )
    assert (await plugin.provides["ui.catalog.read.v1"]({}, None))["instance_ids"] == []


@pytest.mark.asyncio
async def test_shared_settings_and_receipt_store_return_only_published_values(
    tmp_path, monkeypatch
) -> None:
    instance = formatter_instance()
    instance["contributions"].append(_form(instance, "text", "connections", "form.v0"))
    env = CatalogEnv(tmp_path, [instance])
    receipt = {
        "request_id": "same",
        "command_id": "set_case",
        "input": {"case": "upper"},
        "before_revision": "r1",
        "resource_revision": "r2",
        "changed": True,
        "result": {"case": "upper", "private_value": "internal"},
        "private_meta": "internal",
    }

    async def call_ref(ref, values, context):
        if "expected_resource_revision" in values:
            return receipt
        if "request_id" in values:
            return {"status": "done", "receipt": receipt, "private_meta": "internal"}
        return {"case": "upper", "resource_revision": "r2", "private_value": "internal"}

    monkeypatch.setattr(env, "call_ref", call_ref)
    plugin = create({"instance_ids": [], "discover_connections": True}, env)
    catalog = await plugin.provides["ui.catalog.read.v1"]({}, None)
    address = {
        "request_id": "same",
        "instance_id": "formatter",
        "host_epoch": catalog["host_epoch"],
        "catalog_revision": catalog["catalog_revision"],
    }
    query = plugin.provides["ui.catalog.query.v1"]
    read = await query({**address, "query_id": "read_form", "input": {}}, None)
    assert read["result"] == {"case": "upper", "resource_revision": "r2"}
    saved = await plugin.provides["ui.catalog.command.v1"](
        {
            **address,
            "command_id": "set_case",
            "input": {"case": "upper"},
            "expected_resource_revision": "r1",
        },
        None,
    )
    visible = saved["result"]
    assert "private_meta" not in visible and visible["result"] == {"case": "upper"}
    lookup = {**address, "query_id": "request", "input": {"request_id": "same"}}
    assert (await query(lookup, None))["result"] == {
        "status": "done",
        "receipt": visible,
    }
    for key, changed in (("request_id", "different"), ("command_id", "another")):
        original = receipt[key]
        receipt[key] = changed
        rejected = await query(lookup, None)
        assert rejected["error"]["code"] == "unavailable"
        assert "result" not in rejected
        receipt[key] = original

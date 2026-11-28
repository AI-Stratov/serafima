import copy

import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk import ScopedAssistantContextClient

from serafima_assistant.static_context import create


def request(**over):
    value = {
        "conversation_ref": {
            "provider_instance_id": "personal_assistant",
            "conversation_id": "research_2026",
        },
        "turn_id": "turn-arbitrary",
        "query": "Как устроена память? 🧠",
        "max_chars": 4000,
    }
    value.update(over)
    return value


@pytest.mark.asyncio
async def test_arbitrary_request_and_copies_of_config_and_output():
    config = {"blocks": [{"source_ref": "config:base", "text": "Отвечай по-русски."}]}
    expected = copy.deepcopy(config)
    plugin = create(config, None)
    client = ScopedAssistantContextClient(
        plugin.provides["assistant.context.collect.v1"]
    )
    config["blocks"][0]["text"] = "изменено снаружи"
    first = await client.collect(request())
    assert first == expected
    first["blocks"][0]["text"] = "изменён ответ"
    assert (
        await client.collect(
            request(
                query="Другой вопрос",
                conversation_ref={
                    "provider_instance_id": "other",
                    "conversation_id": "another",
                },
            )
        )
        == expected
    )
    assert plugin.requires == {}


@pytest.mark.asyncio
async def test_budget_counts_source_and_text_without_truncation():
    config = {"blocks": [{"source_ref": "α", "text": "Привет 🐈"}]}
    size = len(config["blocks"][0]["source_ref"]) + len(config["blocks"][0]["text"])
    collect = create(config, None).provides["assistant.context.collect.v1"]
    assert await collect(request(max_chars=size), None) == config
    with pytest.raises(ServiceError) as exc:
        await collect(request(max_chars=size - 1), None)
    assert exc.value.code == "assistant_context_limit"
    assert await collect(request(max_chars=size), None) == config


@pytest.mark.asyncio
async def test_explicit_empty_context():
    collect = create({"blocks": []}, None).provides["assistant.context.collect.v1"]
    assert await collect(request(max_chars=1), None) == {"blocks": []}


@pytest.mark.parametrize(
    "config",
    [
        None,
        [],
        {},
        {"blocks": None},
        {"blocks": [], "fallback": True},
        {"blocks": [{}]},
        {"blocks": [{"source_ref": "x", "text": " "}]},
        {"blocks": [{"source_ref": "x", "text": "y", "extra": 1}]},
    ],
)
def test_config_is_exact(config):
    with pytest.raises(ConfigError):
        create(config, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {},
        request(query=""),
        request(max_chars=True),
        request(
            conversation_ref={"provider_instance_id": "a", "conversation_id": "bad id"}
        ),
        {**request(), "extra": 1},
    ],
)
async def test_request_uses_scoped_validator(payload):
    collect = create({"blocks": []}, None).provides["assistant.context.collect.v1"]
    with pytest.raises(ServiceError) as exc:
        await collect(payload, None)
    assert exc.value.code == "bad_request"

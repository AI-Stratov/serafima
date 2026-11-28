import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk import ToolsClient

from serafima_agent_basic.empty_tools import create
from serafima_agent_basic.plugin import create as create_agent


@pytest.mark.asyncio
async def test_empty_catalog_and_unknown_tool_use_existing_sdk():
    plugin = create({}, None)
    client = ToolsClient(
        plugin.provides["tools.list.v0"], plugin.provides["tools.call.v0"]
    )
    assert await client.list() == {"tools": []}
    assert await client.call("read_file", {"path": "anything"}, "call-1") == {
        "status": "error",
        "code": "unknown_tool",
        "message": "неизвестный инструмент: read_file",
    }
    assert plugin.requires == {}


@pytest.mark.parametrize("config", [None, [], {"tools": []}, {"enabled": False}])
def test_config_is_empty_object(config):
    with pytest.raises(ConfigError):
        create(config, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "contract,payload",
    [
        ("tools.list.v0", {"extra": 1}),
        ("tools.list.v0", []),
        ("tools.call.v0", {}),
        ("tools.call.v0", {"name": "bad-name", "arguments": {}, "tool_call_id": "x"}),
        ("tools.call.v0", {"name": "read", "arguments": [], "tool_call_id": "x"}),
    ],
)
async def test_malformed_requests_fail(contract, payload):
    with pytest.raises(ServiceError) as exc:
        await create({}, None).provides[contract](payload, None)
    assert exc.value.code == "bad_request"


@pytest.mark.asyncio
async def test_agent_runs_normal_model_turn_with_no_tools():
    tools = create({}, None)
    calls = []

    class Env:
        async def call(self, alias, payload, context=None):
            if alias == "tools_list":
                return await tools.provides["tools.list.v0"](payload, context)
            if alias == "tools_call":
                raise AssertionError("у пустого каталога нет вызовов")
            assert alias == "model"
            calls.append(payload)
            return {
                "message": {
                    "role": "assistant",
                    "content": "Обычный ответ",
                    "tool_calls": [],
                },
                "finish_reason": "stop",
            }

    agent = create_agent(
        {"max_model_calls": 1, "max_tool_calls": 1, "max_output_tokens": 512}, Env()
    )
    output = await agent.provides["agent.execute.v0"](
        {
            "messages": [
                {"role": "system", "content": "Ты ассистент."},
                {"role": "user", "content": "Произвольный вопрос"},
            ]
        },
        None,
    )
    assert output["text"] == "Обычный ответ"
    assert output["model_calls"] == 1 and output["tool_calls"] == 0
    assert calls[0]["tools"] == []

"""Pinned ready-engine MR analysis preserves existing source and review gates."""

import copy
import importlib
import json
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from importlib.resources import as_file, files

import pytest
from serafima_gitlab.application.agent_analysis import AgentAnalysisPort
from serafima_gitlab.application.review import ReviewService
from serafima_gitlab.infrastructure.reports import ReportStore
from serafima_plugin_api import ConfigError, ServiceError

from test_review_evidence import candidate, snapshot
from test_review_service import CTX, Model, Reader, config, output, reviewer


class EngineEnv:
    def __init__(self, response):
        self.model = Model(response)
        self.records = []
        self.events = []

    async def call(self, alias, payload, context=None):
        self.records.append((alias, copy.deepcopy(payload), context))
        if alias == "tools_list":
            assert payload == {}
            return {"tools": []}
        if alias == "model":
            return await self.model.complete(
                payload["messages"],
                payload["tools"],
                payload["max_output_tokens"],
                context,
            )
        raise AssertionError("Analysis agent attempted a domain tool")

    async def emit(self, kind, payload, context=None):
        self.events.append((kind, copy.deepcopy(payload), context))


@asynccontextmanager
async def analysis_agent(
    engine,
    response,
    *,
    configured_cap=8192,
    service="agent.analyze.v1",
    pinned=("mr-review",),
):
    factory = importlib.import_module(f"serafima_agent_{engine}.plugin").create
    env = EngineEnv(response)
    with as_file(
        files("serafima_procedures").joinpath("resources/skills")
    ) as directory:
        plugin = factory(
            {
                "max_model_calls": 4,
                "max_tool_calls": 8,
                "max_output_tokens": configured_cap,
                "skills_directory": str(directory),
                "pinned_skills": list(pinned),
            },
            env,
        )
        await plugin.open()

        async def invoke(payload, context):
            return await plugin.provides[service](payload, context)

        try:
            yield invoke, env
        finally:
            await plugin.close()


@pytest.fixture(params=("pydantic", "deepagents"))
def engine(request):
    return request.param


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "verdict,status",
    [
        ("supported", "reviewed"),
        ("rejected", "reviewed"),
        ("unknown", "verification_unknown"),
    ],
)
async def test_actual_engine_analysis_retains_anchor_and_independent_review(
    tmp_path, engine, verdict, status
):
    value = snapshot()
    before = copy.deepcopy(value)
    reader, independent = Reader(value), reviewer(verdict)
    async with analysis_agent(engine, output({"findings": [asdict(candidate())]})) as (
        agent,
        env,
    ):
        report = await ReviewService(
            reader,
            AgentAnalysisPort(agent, 8192),
            independent,
            ReportStore(tmp_path),
            config(),
        ).analyze(value.web_url, CTX)
    assert value == before
    assert reader.checks == 1
    assert report["status"] == status
    assert report["revision"] == asdict(value.revision)
    assert report["review_decisions"][0]["verdict"] == verdict
    if verdict == "supported":
        finding = report["findings"][0]
        assert finding["quote"] == "    return value >= 0"
        assert finding["commit_sha"] == value.revision.head_sha
        assert finding["blob_sha256"] == value.sources[1].sha256
    else:
        assert report["findings"] == []
    assert len(env.model.calls) == 1
    messages, tools, cap, context = env.model.calls[0]
    assert tools == [] and cap == 8192 and context is CTX
    assert "Выясни цель изменения" in str(messages)
    assert "return value >= 0" in str(messages)
    assert len(independent.calls) == 1
    review_messages, review_tools, review_cap, review_context = independent.calls[0]
    assert review_tools == [] and review_cap == 8192 and review_context is CTX
    assert "Выясни цель изменения" not in str(review_messages)
    assert len(json.loads(review_messages[-1]["content"])["findings"]) == 1
    assert len(env.events) == 1
    kind, trace, trace_context = env.events[0]
    assert kind == "agent.engine.completed"
    assert trace["engine"] == engine
    assert (
        trace["model_calls"],
        trace["tool_calls"],
        trace["internal_tool_calls"],
    ) == (1, 0, 0)
    assert trace_context is CTX
    assert not any(
        alias in {"tools_list", "tools_call"} for alias, payload, context in env.records
    )


@pytest.mark.asyncio
async def test_actual_engine_candidates_still_pass_existing_anchor_gate(
    tmp_path, engine
):
    bad = asdict(candidate(start_line=1, end_line=1))
    independent = reviewer()
    async with analysis_agent(engine, output({"findings": [bad]})) as (agent, env):
        report = await ReviewService(
            Reader(),
            AgentAnalysisPort(agent, 8192),
            independent,
            ReportStore(tmp_path),
            config(),
        ).analyze("url", CTX)
    assert report["status"] == "verification_unknown"
    assert report["findings"] == []
    assert report["mechanical_rejections"] == [
        {"index": 0, "reason": "line_not_changed"}
    ]
    assert len(env.model.calls) == 1
    assert len(independent.calls) == 1
    assert json.loads(independent.calls[0][0][-1]["content"])["findings"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", [False, True])
async def test_existing_coverage_and_revision_status_survive_agent_analysis(
    tmp_path, engine, partial
):
    reader = Reader(replace(snapshot(), files_complete=not partial), current=partial)
    async with analysis_agent(engine, output({"findings": []})) as (agent, env):
        report = await ReviewService(
            reader,
            AgentAnalysisPort(agent, 8192),
            reviewer(),
            ReportStore(tmp_path),
            config(),
        ).analyze("url", CTX)
    assert report["status"] == ("partial" if partial else "stale")
    assert report["current_revision"] is partial
    assert report["coverage"]["files_complete"] is (not partial)
    assert len(env.model.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["read_file", "load_skill", "load_capability"])
async def test_raw_tool_request_is_unaccepted_without_dispatch_or_second_pass(
    tmp_path, engine, tool_name
):
    raw = {
        "message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "bad", "name": tool_name, "arguments": {"path": "app.py"}}
            ],
        },
        "finish_reason": "tool_calls",
    }
    independent = reviewer()
    async with analysis_agent(engine, raw) as (agent, env):
        report = await ReviewService(
            Reader(),
            AgentAnalysisPort(agent, 8192),
            independent,
            ReportStore(tmp_path),
            config(),
        ).analyze("url", CTX)
    assert report["status"] == "verification_unknown"
    assert report["findings"] == []
    assert independent.calls == []
    assert len(env.model.calls) == 1
    assert env.model.calls[0][1] == []
    assert not any(
        alias in {"tools_list", "tools_call"} for alias, payload, context in env.records
    )
    assert env.events == []
    assert ReportStore(tmp_path).latest(10, 7) is None


def agent_output(**changes):
    text = json.dumps({"findings": []})
    value = {
        "text": text,
        "appended_messages": [{"role": "assistant", "content": text, "tool_calls": []}],
        "model_calls": 1,
        "tool_calls": 0,
    }
    value.update(changes)
    return value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"model_calls": 2},
        {"tool_calls": 1},
        {"model_calls": True},
        {
            "appended_messages": [
                {"role": "assistant", "content": "draft", "tool_calls": []},
                {"role": "assistant", "content": '{"findings": []}', "tool_calls": []},
            ]
        },
        {"appended_messages": [{"role": "user", "content": '{"findings": []}'}]},
    ],
)
async def test_invalid_counter_or_projection_cannot_become_a_verified_report(
    tmp_path, changes
):
    attempts = []

    async def invoke(payload, context):
        attempts.append(payload)
        return agent_output(**changes)

    independent = reviewer()
    report = await ReviewService(
        Reader(),
        AgentAnalysisPort(invoke, 8192),
        independent,
        ReportStore(tmp_path),
        config(),
    ).analyze("url", CTX)
    assert len(attempts) == 1
    assert independent.calls == []
    assert report["status"] == "verification_unknown"
    assert report["findings"] == []
    assert ReportStore(tmp_path).latest(10, 7) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tools,cap", [([], 4096), ([], True), ([{"name": "read"}], 8192)]
)
async def test_cap_or_tool_mismatch_stops_before_agent_execution(tools, cap):
    attempts = []

    async def invoke(payload, context):
        attempts.append(payload)
        return agent_output()

    port = AgentAnalysisPort(invoke, 8192)
    with pytest.raises(ConfigError):
        await port.complete(
            [
                {"role": "system", "content": "Review"},
                {"role": "user", "content": "Snapshot"},
            ],
            tools,
            cap,
            CTX,
        )
    assert attempts == []


@pytest.mark.parametrize("cap", [True, 0, -1, "8192"])
def test_constructor_rejects_an_invalid_cap(cap):
    with pytest.raises(ConfigError):
        AgentAnalysisPort(None, cap)


@pytest.mark.asyncio
@pytest.mark.parametrize("configured_cap,expected_cap", [(65536, 8192), (1024, 1024)])
async def test_bounded_service_constrains_the_actual_model_request(
    tmp_path, engine, configured_cap, expected_cap
):
    async with analysis_agent(
        engine, output({"findings": []}), configured_cap=configured_cap
    ) as (agent, env):
        report = await ReviewService(
            Reader(),
            AgentAnalysisPort(agent, 8192),
            reviewer(),
            ReportStore(tmp_path),
            config(),
        ).analyze("url", CTX)
    assert report["status"] == "reviewed"
    assert len(env.model.calls) == 1
    assert env.model.calls[0][2] == expected_cap
    assert env.model.calls[0][1] == []
    assert not any(
        alias in {"tools_list", "tools_call"} for alias, payload, context in env.records
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"max_output_tokens": True},
        {"max_output_tokens": 0},
        {"max_output_tokens": -1},
        {"max_output_tokens": "8192"},
        {"unknown": True},
        {"tools": []},
    ],
)
async def test_bounded_service_rejects_invalid_input_before_provider_calls(
    engine, change
):
    async with analysis_agent(
        engine, output({"findings": []}), configured_cap=65536
    ) as (agent, env):
        payload = {
            "messages": [
                {"role": "system", "content": "Review"},
                {"role": "user", "content": "Snapshot"},
            ],
            "max_output_tokens": 8192,
            **change,
        }
        with pytest.raises(ServiceError) as caught:
            await agent(payload, CTX)
    assert caught.value.code == "bad_request"
    assert env.records == []
    assert env.events == []


@pytest.mark.asyncio
async def test_bounded_service_refuses_progressive_skills_before_model(engine):
    async with analysis_agent(engine, output({"findings": []}), pinned=()) as (
        agent,
        env,
    ):
        with pytest.raises(ServiceError) as caught:
            await agent(
                {
                    "messages": [
                        {"role": "system", "content": "Review"},
                        {"role": "user", "content": "Snapshot"},
                    ],
                    "max_output_tokens": 8192,
                },
                CTX,
            )
    assert caught.value.code == "analysis_requires_pinned_skills"
    assert env.records == []
    assert env.events == []


@pytest.mark.asyncio
async def test_cap_forwarding_is_explicit_and_messages_are_copied():
    initial = [
        {"role": "system", "content": "Review"},
        {"role": "user", "content": "Snapshot"},
    ]
    before = copy.deepcopy(initial)
    observed = []

    async def invoke(payload, context):
        observed.append(copy.deepcopy(payload))
        payload["messages"][1]["content"] = "changed by service"
        return agent_output()

    result = await AgentAnalysisPort(invoke, 8192).complete(initial, [], 8192, CTX)
    assert observed == [{"messages": before, "max_output_tokens": 8192}]
    assert initial == before
    assert result == {
        "message": agent_output()["appended_messages"][0],
        "finish_reason": "stop",
    }

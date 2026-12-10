"""Converter 에이전트 테스트. 가짜 채팅 모델과 가짜 검색 tool을 쓴다(네트워크 없음)."""

import json
from pathlib import Path

import pytest
from fakes import fake_agent_model
from langchain.agents.structured_output import StructuredOutputValidationError
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import ValidationError

from j2a.graph.agents import converter as converter_mod
from j2a.graph.agents.converter import (
    ConverterError,
    build_converter,
    build_request,
    format_jenkinsfile,
    make_converter_node,
    run_converter,
)
from j2a.graph.state import ConvertResult
from j2a.prompts import load_prompt
from j2a.rag.allowlist import load_allowlist
from j2a.tools.allowlist_lookup import make_allowlist_tool

ROOT = Path(__file__).parent.parent
JENKINSFILE_MIN = (ROOT / "tests" / "fixtures" / "Jenkinsfile.min").read_text("utf-8")
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5
GUIDE_HIT = "[1] data/guide/jenkins-to-actions.md:30-40 | 2. 사내 Runner 목록\n35: | linux | ..."

RESULT = {
    "workflow_yaml": "name: ci\non: push\njobs:\n  build:\n    runs-on: [self-hosted, linux]\n",
    "citations": [
        {
            "yaml_path": "jobs.build.runs-on",
            "value": "[self-hosted, linux]",
            "source": "data/guide/jenkins-to-actions.md:35",
        }
    ],
    "todos": [],
    "unconverted": [],
    "secrets_to_register": [],
}


def make_model():
    return fake_agent_model(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "search_internal_guide", "args": {"query": "agent label"}, "id": "c1"}
                ],
            ),
            AIMessage(content=json.dumps(RESULT, ensure_ascii=False)),
        ]
    )


def make_search_tool(queries: list[str]):
    @tool
    def search_internal_guide(query: str) -> str:
        """가짜 가이드 검색."""
        queries.append(query)
        return GUIDE_HIT

    return search_internal_guide


def test_agent_calls_guide_search_and_returns_convert_result():
    queries: list[str] = []
    model = make_model()
    agent = build_converter(model=model, tools=[make_search_tool(queries)])

    result = run_converter(JENKINSFILE_MIN, agent=agent)

    assert isinstance(result, ConvertResult)
    assert result.workflow_yaml.startswith("name: ci")
    assert result.citations[0].source == "data/guide/jenkins-to-actions.md:35"
    assert queries == ["agent label"]
    # 두 번째 모델 호출에 검색 결과가 tool 메시지로 들어감
    tool_msgs = [m for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert tool_msgs and GUIDE_HIT in tool_msgs[0].content


def test_agent_uses_provider_strategy_and_converter_prompt():
    model = make_model()
    agent = build_converter(model=model, tools=[make_search_tool([])])
    run_converter(JENKINSFILE_MIN, agent=agent)

    assert model.bound["tools"] == ["search_internal_guide"]
    assert model.bound["response_format"]["type"] == "json_schema"
    system = [m for m in model.seen[0] if isinstance(m, SystemMessage)]
    assert system[0].content == load_prompt("converter")


def test_request_has_line_numbers_and_masked_secret():
    jenkinsfile = JENKINSFILE_MIN.replace("make build", f"make build TOKEN={FAKE_TOKEN}")
    model = make_model()
    agent = build_converter(model=model, tools=[make_search_tool([])])
    run_converter(jenkinsfile, agent=agent)

    human = [m for m in model.seen[0] if isinstance(m, HumanMessage)][0].content
    assert "1: pipeline {" in human
    assert "Jenkinsfile:<줄>" in human
    assert FAKE_TOKEN not in human
    assert "***" in human


def test_format_jenkinsfile_numbers_match_source():
    lines = format_jenkinsfile(JENKINSFILE_MIN).splitlines()
    src = JENKINSFILE_MIN.splitlines()
    assert len(lines) == len(src)
    for n, line in enumerate(lines, 1):
        assert line == f"{n}: {src[n - 1]}"


def test_default_tools_are_guide_search_and_allowlist(monkeypatch):
    captured = {}

    def fake_create_agent(model, tools, **kwargs):
        captured["tools"] = {t.name for t in tools}
        return object()

    monkeypatch.setattr(converter_mod, "create_agent", fake_create_agent)
    build_converter(model=make_model())
    # GitHub tool은 없다 (CLAUDE.md GitHub MCP 항목)
    assert captured["tools"] == {"search_internal_guide", "list_allowed_actions"}


def test_missing_structured_response_raises():
    class NoResultAgent:
        def invoke(self, _):
            return {"messages": []}

    with pytest.raises(ConverterError):
        run_converter(JENKINSFILE_MIN, agent=NoResultAgent())


def test_convert_result_requires_fields():
    with pytest.raises(ValidationError):
        ConvertResult.model_validate({"workflow_yaml": "name: ci"})


def test_build_request_wraps_numbered_jenkinsfile():
    req = build_request("pipeline {}")
    assert "```\n1: pipeline {}\n```" in req


# --- Action 목록 조회 tool (T16) ---------------------------------------------


def test_system_prompt_has_no_allowlist_entries():
    prompt = load_prompt("converter")
    assert "list_allowed_actions" in prompt
    for entry in load_allowlist()["actions"]:
        assert entry["uses"] not in prompt


def test_agent_calls_allowlist_tool_and_gets_18_actions():
    model = fake_agent_model(
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "list_allowed_actions", "args": {}, "id": "a1"}],
            ),
            AIMessage(content=json.dumps(RESULT, ensure_ascii=False)),
        ]
    )
    agent = build_converter(model=model, tools=[make_search_tool([]), make_allowlist_tool()])

    run_converter(JENKINSFILE_MIN, agent=agent)

    assert sorted(model.bound["tools"]) == ["list_allowed_actions", "search_internal_guide"]
    tool_msgs = [m for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 1
    for entry in load_allowlist()["actions"]:
        assert entry["uses"] in tool_msgs[0].content


class _TruncatedAgent:
    """출력 토큰 한도로 응답이 잘려 구조화 출력을 읽지 못하는 에이전트."""

    def invoke(self, payload):
        raise StructuredOutputValidationError(
            "ConvertResult", ValueError("Expecting value"), AIMessage(content="")
        )


def test_node_treats_unparsable_output_as_no_result():
    node = make_converter_node(_TruncatedAgent())
    out = node({"jenkinsfile": "pipeline {}", "attempts": 0, "converter_messages": []})
    assert out == {"result": None, "converter_messages": []}


def test_node_keeps_history_when_retry_output_unparsable():
    history = [HumanMessage("요청"), AIMessage("이전 답")]
    node = make_converter_node(_TruncatedAgent())
    out = node(
        {
            "jenkinsfile": "pipeline {}",
            "attempts": 1,
            "converter_messages": history,
            "validation_errors": ["[actionlint] 오류"],
        }
    )
    assert out["result"] is None
    assert out["converter_messages"] == history

"""middleware.py 테스트. 가짜 모델과 가짜 tool로 Converter를 돌린다(네트워크 없음)."""

import json
from pathlib import Path

import pytest
from fakes import fake_agent_model
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from j2a.graph.agents.converter import build_converter
from j2a.graph.state import ConvertResult
from j2a.logging_setup import LOG_FILE, setup_logging
from j2a.masking import MASK
from j2a.middleware import mask_message, mask_structured

PASSWORD = "Fake-Pass-1234!"
AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
URL_PASS = "FakeUrlPass99"
SECRETS = [PASSWORD, AWS_KEY, URL_PASS]
SECRET_TEXT = (
    f"password = '{PASSWORD}'\naws_key: {AWS_KEY}\n"
    f"url: https://deploy:{URL_PASS}@nexus.example.com/repo"
)
GUIDE_HIT = "[1] data/guide/jenkins-to-actions.md:30-40 | 2. 사내 Runner 목록\n35: | linux | ..."


class Settings:
    log_level = "INFO"


def result_json(workflow_yaml: str = "name: ci\non: push\n") -> str:
    return json.dumps(
        {
            "workflow_yaml": workflow_yaml,
            "citations": [],
            "todos": [],
            "unconverted": [],
            "secrets_to_register": [],
        }
    )


def tool_call_message(query: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": "search_internal_guide", "args": {"query": query}, "id": "c1"}],
    )


def make_tool(received: list[str], returns: str = GUIDE_HIT, fail: bool = False):
    @tool
    def search_internal_guide(query: str) -> str:
        """가짜 가이드 검색."""
        received.append(query)
        if fail:
            raise RuntimeError("검색 실패")
        return returns

    return search_internal_guide


def read_events(log_dir: Path, event: str) -> list[dict]:
    path = log_dir / LOG_FILE
    lines = [json.loads(x) for x in path.read_text("utf-8").splitlines() if x]
    return [x for x in lines if x["event"] == event]


def all_text(messages) -> str:
    return "\n".join(str(m.content) + str(getattr(m, "tool_calls", "")) for m in messages)


def test_model_never_sees_secrets_and_llm_call_is_logged(isolated_logs):
    setup_logging(Settings())
    model = fake_agent_model(
        [
            AIMessage(
                content=result_json(),
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )
        ]
    )
    agent = build_converter(model=model, tools=[make_tool([])])

    agent.invoke({"messages": [HumanMessage(SECRET_TEXT)]})

    sent = all_text([m for call in model.seen for m in call])
    assert MASK in sent
    for secret in SECRETS:
        assert secret not in sent
    calls = read_events(isolated_logs, "llm.call")
    assert len(calls) == 1
    assert calls[0]["status"] == "ok"
    assert calls[0]["model"]
    assert calls[0]["total_tokens"] == 15
    assert isinstance(calls[0]["latency_ms"], int)
    log_text = (isolated_logs / LOG_FILE).read_text("utf-8")
    for secret in SECRETS:
        assert secret not in log_text


def test_tool_args_and_results_are_masked(isolated_logs):
    setup_logging(Settings())
    received: list[str] = []
    model = fake_agent_model(
        [tool_call_message(f"password = '{PASSWORD}'"), AIMessage(content=result_json())]
    )
    tool_ = make_tool(received, returns=f"{GUIDE_HIT}\ntoken = {AWS_KEY}")
    agent = build_converter(model=model, tools=[tool_])

    out = agent.invoke({"messages": [HumanMessage("변환해 줘")]})

    assert received == [f"password = '{MASK}'"]
    tool_msgs = [m for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 1
    assert AWS_KEY not in tool_msgs[0].content
    assert MASK in tool_msgs[0].content
    assert PASSWORD not in all_text(out["messages"])
    [event] = read_events(isolated_logs, "tool.call")
    assert event["tool"] == "search_internal_guide"
    assert event["success"] is True
    assert event["sources"] == ["data/guide/jenkins-to-actions.md:30-40"]
    assert event["args"] == {"query": f"password = '{MASK}'"}
    assert len(read_events(isolated_logs, "llm.call")) == 2


def test_model_response_and_structured_output_are_masked():
    model = fake_agent_model([AIMessage(content=result_json(f"env:\n  password: {PASSWORD}\n"))])
    agent = build_converter(model=model, tools=[make_tool([])])

    out = agent.invoke({"messages": [HumanMessage("변환해 줘")]})

    result = out["structured_response"]
    assert isinstance(result, ConvertResult)
    assert PASSWORD not in result.workflow_yaml
    assert f"password: {MASK}" in result.workflow_yaml
    assert PASSWORD not in all_text(out["messages"])


def test_reasoning_blocks_are_left_untouched():
    reasoning = {
        "type": "reasoning_content",
        "reasoning_content": {"text": f"password = '{PASSWORD}'", "signature": "sig"},
    }
    msg = AIMessage(content=[reasoning, {"type": "text", "text": f"token = {AWS_KEY}"}])

    masked = mask_message(msg)

    assert masked.content[0] == reasoning
    assert masked.content[1]["text"] == f"token = {MASK}"


def test_unchanged_message_is_same_object():
    msg = HumanMessage("깨끗한 메시지")
    assert mask_message(msg) is msg


def test_mask_structured_keeps_type():
    result = ConvertResult.model_validate(json.loads(result_json(f"token: {AWS_KEY}")))
    masked = mask_structured(result)
    assert isinstance(masked, ConvertResult)
    assert AWS_KEY not in masked.workflow_yaml


def test_tool_failure_is_logged(isolated_logs):
    setup_logging(Settings())
    model = fake_agent_model([tool_call_message("q"), AIMessage(content=result_json())])
    agent = build_converter(model=model, tools=[make_tool([], fail=True)])

    with pytest.raises(RuntimeError):
        agent.invoke({"messages": [HumanMessage("변환해 줘")]})

    [event] = read_events(isolated_logs, "tool.call")
    assert event["success"] is False
    assert event["error"] == "RuntimeError"
    assert event["level"] == "ERROR"


class BrokenModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise ConnectionError("bedrock 연결 실패")


def test_model_failure_is_logged_and_raised(isolated_logs):
    setup_logging(Settings())
    agent = build_converter(model=BrokenModel(messages=iter([])), tools=[make_tool([])])

    with pytest.raises(ConnectionError):
        agent.invoke({"messages": [HumanMessage("변환해 줘")]})

    [event] = read_events(isolated_logs, "llm.call")
    assert event["status"] == "error"
    assert event["error"] == "ConnectionError"

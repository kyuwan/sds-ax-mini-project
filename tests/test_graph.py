"""graph/builder.py 변환 경로 테스트. 가짜 LLM과 가짜 검증을 쓴다(네트워크 없음)."""

import json
from pathlib import Path

from fakes import fake_agent_model
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.graph import END

from j2a.graph.agents.converter import build_converter
from j2a.graph.builder import build_graph, route_after_validation
from j2a.graph.nodes import validator as validator_mod
from j2a.graph.nodes.validator import (
    ACTIONLINT_TAG,
    CITATION_TAG,
    NO_RESULT_ERROR,
    build_feedback_message,
)

ROOT = Path(__file__).parent.parent
JENKINSFILE_MIN = (ROOT / "tests" / "fixtures" / "Jenkinsfile.min").read_text("utf-8")
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5
ERR = "6:40: label is unknown [runner-label]"


def result_json(yml: str = "on: push\n") -> AIMessage:
    data = {
        "workflow_yaml": yml,
        "citations": [{"yaml_path": "on", "value": "push", "source": "Jenkinsfile:1"}],
        "todos": ["# TODO(j2a): retry(2) - 가이드에 매핑 없음"],
        "unconverted": [],
        "secrets_to_register": [],
    }
    return AIMessage(content=json.dumps(data, ensure_ascii=False))


@tool
def search_internal_guide(query: str) -> str:
    """가짜 가이드 검색."""
    return "[1] data/guide/jenkins-to-actions.md:1-2 | 가짜"


def make_graph(responses, validations, monkeypatch, real_citations=False):
    """응답을 차례로 내는 가짜 모델과, 검증 결과를 차례로 내는 가짜 actionlint로 그래프를 만든다.

    `real_citations`가 거짓이면 인용 검사를 통과로 바꾼다.
    이 파일의 다른 테스트는 actionlint 흐름만 본다.
    """
    model = fake_agent_model(responses)
    queue = list(validations)
    checked: list[str] = []

    def fake_validate(yaml_text):
        checked.append(yaml_text)
        return queue.pop(0)

    monkeypatch.setattr(validator_mod, "validate_workflow", fake_validate)
    if not real_citations:
        monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
    agent = build_converter(model=model, tools=[search_internal_guide])
    return build_graph(converter_agent=agent), model, checked


def initial_state(jenkinsfile: str = JENKINSFILE_MIN) -> dict:
    return {
        "request_id": "req-1",
        "intent": "convert",
        "user_input": "변환해줘",
        "jenkinsfile": jenkinsfile,
        "attempts": 0,
        "validation_errors": [],
        "converter_messages": [],
        "result": None,
        "answer": None,
    }


def test_pass_on_first_try(monkeypatch):
    graph, model, checked = make_graph([result_json()], [[]], monkeypatch)

    final = graph.invoke(initial_state())

    assert final["result"].workflow_yaml == "on: push\n"
    assert final["attempts"] == 0
    assert final["validation_errors"] == []
    assert final["answer"] is None
    assert len(model.seen) == 1
    assert checked == ["on: push\n"]


def test_retry_appends_feedback_without_editing_history(monkeypatch):
    graph, model, _ = make_graph(
        [result_json("bad: 1\n"), result_json("on: push\n")], [[ERR], []], monkeypatch
    )

    final = graph.invoke(initial_state())

    assert final["attempts"] == 1
    assert final["result"].workflow_yaml == "on: push\n"
    first, second = model.seen
    # 이전 메시지는 그대로이고, 그 뒤에 이전 응답과 피드백 메시지가 덧붙는다
    assert [m.content for m in second[: len(first)]] == [m.content for m in first]
    assert isinstance(second[-1], HumanMessage)
    assert second[-1].content == build_feedback_message([f"{ACTIONLINT_TAG} {ERR}"])


def test_ends_with_failure_report_after_three_failures(monkeypatch):
    graph, model, checked = make_graph(
        [result_json("bad: 1\n"), result_json("bad: 2\n"), result_json("bad: 3\n")],
        [[ERR], [ERR], [ERR]],
        monkeypatch,
    )

    final = graph.invoke(initial_state())

    assert len(model.seen) == 3
    assert len(checked) == 3
    assert final["attempts"] == 3
    assert final["validation_errors"] == [f"{ACTIONLINT_TAG} {ERR}"]
    report = final["answer"]
    assert "3회" in report and "PR로 만들 수 없습니다" in report
    assert ERR in report
    assert "bad: 3" in report
    assert "TODO(j2a)" in report


def test_input_is_masked_before_llm(monkeypatch):
    jenkinsfile = JENKINSFILE_MIN.replace("make build", f"make build TOKEN={FAKE_TOKEN}")
    graph, model, _ = make_graph([result_json()], [[]], monkeypatch)

    final = graph.invoke(initial_state(jenkinsfile))

    assert FAKE_TOKEN not in final["jenkinsfile"]
    sent = "\n".join(str(m.content) for m in model.seen[0])
    assert FAKE_TOKEN not in sent
    assert "***" in sent


def test_missing_structured_output_is_retried(monkeypatch):
    """Converter가 구조화 출력을 주지 않으면 Validator 실패로 처리되어 다시 변환한다."""
    from j2a.graph.state import ConvertResult

    good = ConvertResult.model_validate_json(result_json().content)

    class StubAgent:
        def __init__(self):
            self.calls = []

        def invoke(self, payload):
            msgs = payload["messages"]
            self.calls.append(msgs)
            reply = AIMessage(content="결과")
            out = {"messages": [*msgs, reply]}
            if len(self.calls) > 1:
                out["structured_response"] = good
            return out

    queue = [[]]
    monkeypatch.setattr(validator_mod, "validate_workflow", lambda y: queue.pop(0))
    monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
    agent = StubAgent()

    final = build_graph(converter_agent=agent).invoke(initial_state())

    assert len(agent.calls) == 2
    assert agent.calls[1][-1].content == build_feedback_message([NO_RESULT_ERROR])
    assert final["attempts"] == 1
    assert final["result"] == good


GUIDE = "data/guide/jenkins-to-actions.md"
_GUIDE_LINES = (ROOT / GUIDE).read_text(encoding="utf-8").splitlines()
DEFAULT_LINE = _GUIDE_LINES.index("    pull_request:") + 1  # 15절 트리거 기본값


def cited_json(source: str) -> AIMessage:
    """`on.pull_request` 하나를 `source`로 인용한 결과."""
    data = {
        "workflow_yaml": "on:\n  pull_request:\n",
        "citations": [{"yaml_path": "on.pull_request", "value": "", "source": source}],
        "todos": [],
        "unconverted": [],
        "secrets_to_register": [],
    }
    return AIMessage(content=json.dumps(data, ensure_ascii=False))


def test_citation_failure_is_sent_as_new_message(monkeypatch):
    """(T19) 실제 인용 검사기: 1회차 인용 실패 → 2회차에 오류 메시지를 받고 이전 메시지는 그대로."""
    graph, model, _ = make_graph(
        [cited_json("Jenkinsfile:99"), cited_json(f"{GUIDE}:{DEFAULT_LINE}")],
        [[], []],
        monkeypatch,
        real_citations=True,
    )

    final = graph.invoke(initial_state())

    assert final["attempts"] == 1
    assert final["validation_errors"] == []
    first, second = model.seen
    assert [m.content for m in second[: len(first)]] == [m.content for m in first]
    feedback = second[-1]
    assert isinstance(feedback, HumanMessage)
    assert f"{CITATION_TAG} on.pull_request: Jenkinsfile:99" in feedback.content
    assert "없는 줄입니다" in feedback.content


def test_route_after_validation_boundaries():
    assert route_after_validation({"validation_errors": [], "attempts": 3}) == END
    assert route_after_validation({"validation_errors": [ERR], "attempts": 2}) == "converter"
    assert route_after_validation({"validation_errors": [ERR], "attempts": 3}) == "failure_report"

"""Guard 진입점과 의도별 라우팅 테스트 (T24). 가짜 Guard·Converter를 쓴다(네트워크 없음)."""

import json
from pathlib import Path

import pytest
from fakes import FakeGuardModel
from langchain_core.messages import AIMessage

from j2a.graph import builder
from j2a.graph.builder import (
    ASK_REPO_MESSAGE,
    NEED_JENKINSFILE_MESSAGE,
    PR_USE_COMMAND_MESSAGE,
    build_graph,
    route_by_intent,
    run_conversion,
    run_request,
)
from j2a.graph.nodes import validator as validator_mod
from j2a.graph.nodes.guard import REFUSAL_MESSAGE
from j2a.graph.state import GuardDecision

ROOT = Path(__file__).parent.parent
JENKINSFILE_MIN = (ROOT / "tests" / "fixtures" / "Jenkinsfile.min").read_text("utf-8")
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5


class StubConverter:
    """구조화 출력을 바로 돌려주는 가짜 Converter. 호출 횟수를 센다."""

    def __init__(self):
        self.calls = 0

    def invoke(self, payload):
        from j2a.graph.state import ConvertResult

        self.calls += 1
        data = {
            "workflow_yaml": "on: push\n",
            "citations": [],
            "todos": [],
            "unconverted": [],
            "secrets_to_register": [],
        }
        reply = AIMessage(content=json.dumps(data))
        return {
            "messages": [*payload["messages"], reply],
            "structured_response": ConvertResult.model_validate(data),
        }


@pytest.fixture
def passing_validator(monkeypatch):
    monkeypatch.setattr(validator_mod, "validate_workflow", lambda y: [])
    monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])


def decision(in_scope=True, intent="qa", repo=None, reason="이유") -> GuardDecision:
    return GuardDecision(in_scope=in_scope, intent=intent, repo=repo, reason=reason)


QA_ANSWER = "가짜 QA 답변"


def fake_qa_node(state):
    return {"answer": QA_ANSWER}


def run(reply, user_input="질문", jenkinsfile=None, qa_node=fake_qa_node):
    guard = FakeGuardModel(reply)
    converter = StubConverter()
    graph = build_graph(converter_agent=converter, guard_model=guard, qa_node=qa_node)
    final = run_request(user_input, jenkinsfile=jenkinsfile, graph=graph, request_id="r-1")
    return final, guard, converter


def test_out_of_scope_is_refused():
    final, guard, converter = run(decision(False, "refuse", reason="날씨 질문"), "오늘 날씨?")

    assert final["intent"] == "refuse"
    assert final["guard"].in_scope is False
    assert final["answer"].startswith(REFUSAL_MESSAGE)
    assert "(판정 사유: 날씨 질문)" in final["answer"]
    assert len(guard.seen) == 1
    assert converter.calls == 0


def test_pr_without_repo_asks_again():
    final, _, converter = run(decision(True, "pr"), "PR 만들어줘", JENKINSFILE_MIN)

    assert final["intent"] == "pr"
    assert final["answer"] == ASK_REPO_MESSAGE
    assert converter.calls == 0


def test_pr_with_repo_is_not_supported_yet():
    final, _, converter = run(
        decision(True, "pr", repo="octo/app"), "octo/app에 PR 만들어줘", JENKINSFILE_MIN
    )

    assert final["repo"] == "octo/app"
    assert final["answer"] == PR_USE_COMMAND_MESSAGE
    assert converter.calls == 0


def test_convert_without_jenkinsfile_gets_notice():
    final, _, converter = run(decision(True, "convert"), "이 파이프라인 변환해줘")

    assert final["answer"] == NEED_JENKINSFILE_MESSAGE
    assert converter.calls == 0


def test_convert_with_jenkinsfile_goes_to_converter(passing_validator):
    final, _, converter = run(decision(True, "convert"), "변환해줘", JENKINSFILE_MIN)

    assert converter.calls == 1
    assert final["result"].workflow_yaml == "on: push\n"
    assert final["validation_errors"] == []


def test_qa_goes_to_qa_node():
    final, _, converter = run(decision(True, "qa"), "withCredentials는 어떻게 바꿔?")

    assert final["intent"] == "qa"
    assert final["answer"] == QA_ANSWER
    assert converter.calls == 0


def test_in_scope_refuse_is_routed_to_qa():
    """범위 안인데 LLM이 refuse로 답하면 거부하지 않고 qa로 보낸다."""
    final, _, _ = run(decision(True, "refuse"), "runs-on에 뭘 써?")

    assert final["intent"] == "qa"
    assert final["answer"] == QA_ANSWER


def test_qa_node_can_be_replaced():
    seen = {}

    def qa_node(state):
        seen["input"] = state["user_input"]
        return {"answer": "답변"}

    final, _, _ = run(decision(True, "qa"), f"토큰 {FAKE_TOKEN} 등록법", qa_node=qa_node)

    assert final["answer"] == "답변"
    assert FAKE_TOKEN not in seen["input"]  # 진입 노드에서 마스킹된 입력을 받는다


def test_guard_sees_masked_input():
    final, guard, _ = run(decision(False, "refuse"), f"이 토큰 {FAKE_TOKEN} 뭐야?")

    sent = "\n".join(str(m.content) for m in guard.seen[0])
    assert FAKE_TOKEN not in sent
    assert FAKE_TOKEN not in final["user_input"]


def test_preset_intent_skips_guard(passing_validator):
    guard = FakeGuardModel(AssertionError("Guard를 부르면 안 된다"))
    converter = StubConverter()
    graph = build_graph(converter_agent=converter, guard_model=guard)

    final = run_conversion(JENKINSFILE_MIN, graph=graph, request_id="r-2")

    assert guard.seen == []
    assert final["guard"] is None
    assert converter.calls == 1
    assert final["result"] is not None


def test_guard_model_is_not_built_without_guard_call(monkeypatch, passing_validator):
    """Guard 모델은 Guard가 처음 불릴 때 만든다. 변환만 하면 만들지 않는다."""
    from j2a.graph.nodes import guard as guard_mod

    def fail(*a, **k):
        raise AssertionError("만들면 안 된다")

    monkeypatch.setattr(guard_mod, "get_chat_model", fail)
    graph = build_graph(converter_agent=StubConverter())

    final = run_conversion(JENKINSFILE_MIN, graph=graph)

    assert final["result"] is not None


@pytest.mark.parametrize(
    ("state", "route"),
    [
        ({"intent": "refuse"}, "refuse"),
        ({"intent": "pr"}, "ask_repo"),
        ({"intent": "pr", "repo": "octo/app"}, "notice"),
        ({"intent": "convert"}, "notice"),
        ({"intent": "convert", "jenkinsfile": "x"}, "converter"),
        ({"intent": "qa"}, "qa"),
    ],
)
def test_route_by_intent(state, route):
    assert route_by_intent(state) == route


def test_request_end_logs_intent(monkeypatch):
    events = []
    monkeypatch.setattr(builder, "log_event", lambda event, **f: events.append((event, f)))

    run(decision(False, "refuse"), "날씨")

    start = dict(events)["request.start"]
    end = dict(events)["request.end"]
    assert start["intent"] == "guard"
    assert end["intent"] == "refuse"
    assert end["status"] == "answered"

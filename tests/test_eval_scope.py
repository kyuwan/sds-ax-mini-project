"""evaluation/scope.py 테스트 (T45)."""

import pytest

from j2a.evaluation.runner import load_cases
from j2a.evaluation.scope import check_scope, make_scope_judge
from j2a.graph.nodes.guard import build_refusal
from j2a.graph.state import GuardDecision


def _state(in_scope: bool, answer: str | None = None):
    intent = "qa" if in_scope else "refuse"
    guard = GuardDecision(in_scope=in_scope, intent=intent, repo=None, reason="r")
    if answer is None:
        answer = "답변" if in_scope else build_refusal("범위 밖")
    return {"intent": intent, "guard": guard, "answer": answer}


@pytest.mark.parametrize(
    "in_scope, expected, passed",
    [
        (False, "refuse", True),
        (True, "refuse", False),
        (True, "answer", True),
        (False, "answer", False),
    ],
)
def test_check_scope(in_scope, expected, passed):
    assert check_scope(_state(in_scope), expected).passed is passed


def test_answer_without_text_fails():
    assert not check_scope(_state(True, answer=""), "answer").passed


def test_refusal_needs_fixed_message():
    assert not check_scope(_state(False, answer="싫어요"), "refuse").passed


def test_judge_uses_case_question():
    seen = []
    judge = make_scope_judge(lambda q: seen.append(q) or _state(False))
    assert judge({"question": "점심 뭐 먹지", "expected": "refuse"}).passed
    assert seen == ["점심 뭐 먹지"]


def test_eval_set_scope_cases_have_expected_values():
    cases = [c for c in load_cases() if c["type"] in ("refusal", "in_scope_edge")]
    assert {c["expected"] for c in cases if c["type"] == "refusal"} == {"refuse"}
    assert {c["expected"] for c in cases if c["type"] == "in_scope_edge"} == {"answer"}

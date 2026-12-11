"""Guard 노드 테스트 (T23). 가짜 구조화 출력 모델을 쓴다(네트워크 없음)."""

import pytest
from fakes import FakeGuardModel

from j2a.graph.nodes.guard import (
    REFUSAL_MESSAGE,
    GuardError,
    build_refusal,
    classify,
    make_guard_node,
    normalize_decision,
    normalize_repo,
    refuse_node,
)
from j2a.graph.state import GuardDecision
from j2a.llm import STRUCTURED_OUTPUT_METHOD

FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5


def decision(in_scope=True, intent="qa", repo=None, reason="이유") -> GuardDecision:
    return GuardDecision(in_scope=in_scope, intent=intent, repo=repo, reason=reason)


def test_out_of_scope_gets_fixed_refusal():
    model = FakeGuardModel(decision(False, "refuse", reason="요리 질문이라 범위 밖입니다."))
    node = make_guard_node(model)

    update = node({"user_input": "김치찌개 끓이는 법 알려줘", "jenkinsfile": None})
    answer = refuse_node({**update})["answer"]

    assert update["intent"] == "refuse"
    assert update["guard"].in_scope is False
    assert answer.startswith(REFUSAL_MESSAGE)
    assert "(판정 사유: 요리 질문이라 범위 밖입니다.)" in answer


def test_uses_json_schema_structured_output_with_masked_input():
    model = FakeGuardModel(decision())

    classify(f"GITHUB_TOKEN={FAKE_TOKEN} 이거 어떻게 등록해?", model=model)

    assert model.schema is GuardDecision
    assert model.method == STRUCTURED_OUTPUT_METHOD
    sent = "\n".join(str(m.content) for m in model.seen[0])
    assert FAKE_TOKEN not in sent
    assert "***" in sent
    assert "첨부된 Jenkinsfile: 없음" in sent


def test_refusal_reason_is_masked_and_one_line():
    answer = build_refusal(f"토큰 {FAKE_TOKEN}\n이 들어 있는\n요청")

    assert FAKE_TOKEN not in answer
    lines = answer.splitlines()
    assert lines[0] == REFUSAL_MESSAGE
    assert len(lines) == 2
    assert lines[1].startswith("(판정 사유: 토큰 ***")


def test_refusal_reason_is_truncated():
    answer = build_refusal("가" * 500)

    assert len(answer.splitlines()[1]) < 230
    assert answer.endswith("…)")


@pytest.mark.parametrize(
    ("raw", "intent"),
    [
        (decision(False, "qa"), "refuse"),  # 범위 밖이면 의도와 상관없이 거부
        (decision(False, "convert"), "refuse"),
        (decision(True, "refuse"), "qa"),  # 범위 안인데 거부면 qa로
        (decision(True, "convert"), "convert"),
        (decision(True, "pr", repo="octo/app"), "pr"),
    ],
)
def test_normalize_intent(raw, intent):
    assert normalize_decision(raw).intent == intent


def test_repo_kept_only_for_pr():
    assert normalize_decision(decision(True, "qa", repo="octo/app")).repo is None
    assert normalize_decision(decision(True, "pr", repo="octo/app")).repo == "octo/app"


@pytest.mark.parametrize(
    ("repo", "expected"),
    [
        ("octo/app", "octo/app"),
        ("https://github.com/octo/app.git", "octo/app"),
        ("github.com/octo/my.app/", "octo/my.app"),
        ("octo", None),
        ("octo/app/extra", None),
        ("-octo/app", None),
        ("octo/..", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_repo(repo, expected):
    assert normalize_repo(repo) == expected


def test_guard_node_keeps_given_repo():
    node = make_guard_node(FakeGuardModel(decision(True, "pr", repo=None)))

    update = node({"user_input": "PR 만들어줘", "jenkinsfile": "x", "repo": "octo/app"})

    assert update["repo"] == "octo/app"


def test_guard_tells_whether_jenkinsfile_is_attached():
    model = FakeGuardModel(decision(True, "convert"))
    make_guard_node(model)({"user_input": "변환해줘", "jenkinsfile": "pipeline {}"})

    sent = str(model.seen[0][1].content)
    assert "첨부된 Jenkinsfile: 있음" in sent
    assert "pipeline" not in sent  # Jenkinsfile 본문은 보내지 않는다


def test_llm_failure_raises_instead_of_refusing():
    model = FakeGuardModel(RuntimeError("boom"))

    with pytest.raises(GuardError):
        classify("Jenkins agent label이 뭐야?", model=model)


def test_dict_reply_is_accepted():
    reply = {"in_scope": False, "intent": "refuse", "repo": None, "reason": "날씨"}

    assert classify("오늘 날씨", model=FakeGuardModel(reply)).intent == "refuse"


def test_guard_logs_llm_call_with_model_and_tokens(monkeypatch):
    """에이전트가 아닌 LLM 호출도 모델·토큰 수·지연을 남긴다 (SERVICE.md 4.3절)."""
    from j2a import llm

    events = []
    monkeypatch.setattr(llm, "log_event", lambda event, **f: events.append((event, f)))

    classify("Jenkins agent label이 뭐야?", model=FakeGuardModel(decision()))

    calls = [f for e, f in events if e == "llm.call"]
    assert len(calls) == 1
    call = calls[0]
    assert call["purpose"] == "guard" and call["status"] == "ok"
    assert call["model"] == "FakeGuardModel"
    assert (call["input_tokens"], call["output_tokens"], call["total_tokens"]) == (10, 5, 15)
    assert isinstance(call["latency_ms"], int)


def test_guard_logs_failed_llm_call(monkeypatch):
    from j2a import llm

    events = []
    monkeypatch.setattr(llm, "log_event", lambda event, **f: events.append((event, f)))

    with pytest.raises(GuardError):
        classify("Jenkins agent label이 뭐야?", model=FakeGuardModel(RuntimeError("boom")))

    calls = [f for e, f in events if e == "llm.call"]
    assert [(c["status"], c["error"]) for c in calls] == [("error", "RuntimeError")]

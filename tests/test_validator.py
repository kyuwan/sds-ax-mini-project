"""graph/nodes/validator.py 테스트. actionlint 호출은 가짜로 바꾼다."""

from pathlib import Path

import pytest

from j2a.graph.nodes import validator as validator_mod
from j2a.graph.nodes.validator import (
    ACTIONLINT_TAG,
    CITATION_TAG,
    NO_RESULT_ERROR,
    build_feedback_message,
    validator_node,
)
from j2a.graph.state import Citation, ConvertResult

GUIDE = "data/guide/jenkins-to-actions.md"
_GUIDE_LINES = (Path(__file__).parent.parent / GUIDE).read_text(encoding="utf-8").splitlines()
# 15절 트리거 기본값 yaml 블록의 `pull_request:` 줄
DEFAULT_LINE = _GUIDE_LINES.index("    pull_request:") + 1
CITED = Citation(yaml_path="on.pull_request", value="", source=f"{GUIDE}:{DEFAULT_LINE}")
RESULT = ConvertResult(
    workflow_yaml="on:\n  pull_request:\n",
    citations=[CITED],
    todos=[],
    unconverted=[],
    secrets_to_register=[],
)
JENKINSFILE = "pipeline {\n}\n"


@pytest.fixture
def lint(monkeypatch):
    """actionlint를 가짜로 바꾼다. 돌려줄 오류를 정하고, 받은 yml을 기록한다."""
    seen: list[str] = []
    errors: list[str] = []

    def validate(yaml_text):
        seen.append(yaml_text)
        return list(errors)

    monkeypatch.setattr(validator_mod, "validate_workflow", validate)
    return errors, seen


def state(result=RESULT, **extra):
    return {"result": result, "jenkinsfile": JENKINSFILE, **extra}


def test_pass_clears_errors_and_keeps_attempts(lint):
    _, seen = lint
    update = validator_node(state(attempts=1, validation_errors=["old"]))

    assert update == {"validation_errors": []}
    assert seen == ["on:\n  pull_request:\n"]


def test_actionlint_failure_is_tagged_and_increments_attempts(lint):
    errors, _ = lint
    errors.append("3:3: runs-on 없음 [syntax-check]")

    update = validator_node(state(attempts=1))

    assert update == {
        "validation_errors": [f"{ACTIONLINT_TAG} 3:3: runs-on 없음 [syntax-check]"],
        "attempts": 2,
    }


def test_citation_failure_is_tagged(lint):
    bad = RESULT.model_copy(
        update={"citations": [CITED.model_copy(update={"source": "Jenkinsfile:99"})]}
    )

    update = validator_node(state(bad))

    assert update["attempts"] == 1
    assert update["validation_errors"]
    assert all(e.startswith(f"{CITATION_TAG} ") for e in update["validation_errors"])
    assert any("Jenkinsfile:99" in e for e in update["validation_errors"])


def test_actionlint_and_citation_errors_are_combined(lint):
    errors, _ = lint
    errors.append("1:1: 오류 [syntax-check]")
    no_cite = RESULT.model_copy(update={"citations": []})

    found = validator_node(state(no_cite))["validation_errors"]

    assert found[0] == f"{ACTIONLINT_TAG} 1:1: 오류 [syntax-check]"
    assert any(e.startswith(f"{CITATION_TAG} on.pull_request: 인용이 없습니다") for e in found)


def test_attempts_default_to_zero(lint):
    lint[0].append("오류")
    assert validator_node(state())["attempts"] == 1


def test_missing_result_is_failure(lint):
    _, seen = lint
    update = validator_node(state(None, attempts=0))

    assert update == {"validation_errors": [NO_RESULT_ERROR], "attempts": 1}
    assert seen == []


def test_feedback_message_lists_all_errors():
    errors = [f"{ACTIONLINT_TAG} 3:3: a [syntax-check]", f"{CITATION_TAG} on: 인용이 없습니다."]
    msg = build_feedback_message(errors)
    assert "검증에 실패했다" in msg
    for e in errors:
        assert f"- {e}" in msg

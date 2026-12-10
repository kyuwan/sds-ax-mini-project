"""graph/nodes/validator.py 테스트. actionlint 호출은 가짜로 바꾼다."""

from j2a.graph.nodes import validator as validator_mod
from j2a.graph.nodes.validator import (
    NO_RESULT_ERROR,
    build_feedback_message,
    validator_node,
)
from j2a.graph.state import ConvertResult

RESULT = ConvertResult(
    workflow_yaml="on: push\n",
    citations=[],
    todos=[],
    unconverted=[],
    secrets_to_register=[],
)


def fake_validate(errors):
    seen = []

    def validate(yaml_text):
        seen.append(yaml_text)
        return list(errors)

    return validate, seen


def test_pass_clears_errors_and_keeps_attempts(monkeypatch):
    validate, seen = fake_validate([])
    monkeypatch.setattr(validator_mod, "validate_workflow", validate)

    update = validator_node({"result": RESULT, "attempts": 1, "validation_errors": ["old"]})

    assert update == {"validation_errors": []}
    assert seen == ["on: push\n"]


def test_fail_records_errors_and_increments_attempts(monkeypatch):
    validate, _ = fake_validate(["3:3: runs-on 없음 [syntax-check]"])
    monkeypatch.setattr(validator_mod, "validate_workflow", validate)

    update = validator_node({"result": RESULT, "attempts": 1})

    assert update == {"validation_errors": ["3:3: runs-on 없음 [syntax-check]"], "attempts": 2}


def test_attempts_default_to_zero(monkeypatch):
    validate, _ = fake_validate(["오류"])
    monkeypatch.setattr(validator_mod, "validate_workflow", validate)

    assert validator_node({"result": RESULT})["attempts"] == 1


def test_missing_result_is_failure(monkeypatch):
    validate, seen = fake_validate([])
    monkeypatch.setattr(validator_mod, "validate_workflow", validate)

    update = validator_node({"result": None, "attempts": 0})

    assert update == {"validation_errors": [NO_RESULT_ERROR], "attempts": 1}
    assert seen == []


def test_feedback_message_lists_all_errors():
    errors = ["3:3: a [syntax-check]", "5:20: b [expression]"]
    msg = build_feedback_message(errors)
    assert "actionlint" in msg
    for e in errors:
        assert f"- {e}" in msg

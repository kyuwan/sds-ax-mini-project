"""개발용 측정 스크립트의 오류 분류 테스트 (T41b). 변환·LLM은 부르지 않는다."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import dev_measure  # noqa: E402
from dev_measure import classify, field_of, summarize  # noqa: E402

TOO_OLD = (
    '[actionlint] 7:15: the runner of "actions/upload-artifact@v3" action is too old to run on '
    "GitHub Actions. update the action's version to fix this issue [action]"
)


@pytest.mark.parametrize(
    "error, kind",
    [
        (TOO_OLD, "actionlint:too_old"),
        ('[actionlint] 3:9: property "x" is not defined [expression]', "actionlint:expression"),
        (
            "[인용] a.b: Jenkinsfile:9 - 인용한 값 'x'이 yml의 값과 다릅니다.",
            "citation:value_mismatch",
        ),
        (
            "[인용] a.run: Jenkinsfile:2 - 인용한 줄에 값의 근거가 없습니다. 명령의 단어 'x'이",
            "citation:run_no_evidence",
        ),
        (
            "[인용] a.if: g.md:1 - 인용한 줄에 값의 근거가 없습니다. 값이 나오는",
            "citation:no_evidence",
        ),
        ("[인용] a.b: 인용이 없습니다. 이 값의 근거", "citation:missing"),
        ('[인용] a.b: Jenkinsfile에 없는 값은 가이드에 "기본값"으로', "citation:not_default"),
        (
            "[인용] a.uses: `uses` 값 'x'은 Action allowlist에 없습니다.",
            "citation:uses_not_allowed",
        ),
        ("Converter가 변환 결과를 돌려주지 않았습니다.", "other"),
    ],
)
def test_classify(error, kind):
    assert classify(error) == kind


@pytest.mark.parametrize(
    "error, field",
    [
        ("[인용] jobs.a.steps[2].with.name: g.md:1 - x", "with.name"),
        ("[인용] jobs.a.needs[0]: g.md:1 - x", "needs"),
        ("[인용] jobs.a.steps[0].env.V: J:1 - x", "env.V"),
        ("[인용] jobs.a.if: g.md:1 - x", "if"),
        (TOO_OLD, None),
    ],
)
def test_field_of(error, field):
    assert field_of(error) == field


def test_summarize_counts_first_and_final_attempts():
    fail = {"passed": False, "kinds": {"citation:missing": 2}, "fields": {"if": 2}}
    fixed = {"passed": False, "kinds": {"actionlint:too_old": 1}, "fields": {}}
    rows = [
        {"passed": True, "history": [{"passed": True, "kinds": {}, "fields": {}}]},
        {"passed": False, "history": [fail, fixed, fixed]},
    ]
    s = summarize(rows)
    assert (s["samples"], s["passed"], s["first_try_passed"]) == (2, 1, 1)
    assert s["first_attempt_kinds"] == {"citation:missing": 2}
    assert s["final_failure_kinds"] == {"actionlint:too_old": 1}
    assert s["first_attempt_fields"] == {"if": 2}


def test_final_keeps_masked_yaml_and_citations():
    from j2a.graph.state import Citation, ConvertResult

    token = "ghp_" + "a1B2c3D4" * 5
    result = ConvertResult(
        workflow_yaml=f"on: push\n# {token}\n",
        citations=[Citation(yaml_path="on", value=token, source="Jenkinsfile:1")],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    final = dev_measure._final(result)
    assert token not in str(final)
    assert final["citations"][0]["source"] == "Jenkinsfile:1"
    assert dev_measure._final(None) is None

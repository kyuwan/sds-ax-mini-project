"""graph/nodes/report.py 변환 보고서 테스트 (SERVICE.md 3.1절)."""

from j2a.graph.nodes.report import SECTIONS, build_report
from j2a.graph.state import Citation, ConvertResult, UnconvertedItem

FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5

RESULT = ConvertResult(
    workflow_yaml="on: push\njobs: {}\n",
    citations=[
        Citation(yaml_path="on", value="push", source="Jenkinsfile:3"),
        Citation(
            yaml_path="jobs.build.steps[0].run",
            value="make a | tee log\nmake b",
            source="Jenkinsfile:6",
        ),
    ],
    todos=["# TODO(j2a): retry(2) - 가이드에 매핑 없음"],
    unconverted=[UnconvertedItem(item="agent { kubernetes {} }", reason="사내 runner 없음")],
    secrets_to_register=["NEXUS_DEPLOY_USERNAME"],
)
EMPTY = ConvertResult(
    workflow_yaml="on: push\n", citations=[], todos=[], unconverted=[], secrets_to_register=[]
)


def test_success_report_has_all_sections_and_items():
    report = build_report({"result": RESULT, "attempts": 1, "validation_errors": []})

    for title in SECTIONS:
        assert f"## {title}" in report
    assert "| `on` | push | `Jenkinsfile:3` |" in report
    # 여러 줄 값은 첫 줄만, `|`는 이스케이프
    assert "| make a \\| tee log … | `Jenkinsfile:6` |" in report
    assert "- # TODO(j2a): retry(2)" in report
    assert "- agent { kubernetes {} }: 사내 runner 없음" in report
    assert "- NEXUS_DEPLOY_USERNAME" in report
    assert "통과 (시도 2회)" in report
    assert "마지막 yml" not in report


def test_empty_sections_say_none():
    report = build_report({"result": EMPTY, "attempts": 0, "validation_errors": []})
    for title in SECTIONS:
        assert f"## {title}" in report
    assert report.count("- 없음") == 4
    assert "통과 (시도 1회)" in report


def test_failure_report_has_all_sections_errors_and_last_yml():
    errors = ["[actionlint] 1:1: 오류", "[인용] on: 인용이 없습니다."]
    report = build_report({"result": RESULT, "attempts": 3, "validation_errors": errors})

    for title in SECTIONS:
        assert f"## {title}" in report
    assert "3회 시도했지만" in report and "PR로 만들 수 없습니다" in report
    assert "실패 (시도 3회)" in report
    for e in errors:
        assert f"  - {e}" in report
    assert "## 마지막 yml" in report and "jobs: {}" in report


def test_failure_without_result():
    report = build_report({"result": None, "attempts": 3, "validation_errors": ["결과 없음"]})
    for title in SECTIONS:
        assert f"## {title}" in report
    assert "마지막 yml" not in report


def test_report_is_masked():
    leaky = EMPTY.model_copy(update={"todos": [f"TOKEN={FAKE_TOKEN}"]})
    report = build_report({"result": leaky, "attempts": 0, "validation_errors": []})
    assert FAKE_TOKEN not in report

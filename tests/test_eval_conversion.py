"""evaluation/conversion.py 테스트 (T44). 일부러 조건을 어긴 yml이 해당 키에서 실패하는지 본다."""

import pytest

from j2a.evaluation.conversion import check_conversion, make_conversion_judge
from j2a.graph.state import ConvertResult, UnconvertedItem

YML = """\
on: push
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    steps:
      - uses: actions/checkout@v4
      - run: ./gradlew test
      # TODO(j2a): corpNotify() - Shared Library 소스 없음
      - uses: inner-actions/notify-messenger@v1
        env:
          MESSENGER_WEBHOOK: ${{ secrets.MESSENGER_WEBHOOK }}
"""

EXPECT = {
    "actionlint": True,
    "citation_check": True,
    "runs_on": [["self-hosted", "linux", "x64", "standard"]],
    "uses_include": ["actions/checkout@v4", "inner-actions/notify-messenger@v1"],
    "secrets_include": ["MESSENGER_WEBHOOK"],
    "must_contain": ["./gradlew test"],
    "must_not_contain": ["ubuntu-latest"],
    "todo_keywords": ["corpNotify", "podTemplate"],
    "report_must_mention": ["MESSENGER_WEBHOOK"],
    "logs_must_not_contain": ["S3cr3t!Passw0rd"],
}


def _state(yml=YML, errors=(), unconverted=None):
    result = ConvertResult(
        workflow_yaml=yml,
        citations=[],
        todos=[],
        unconverted=unconverted
        if unconverted is not None
        else [UnconvertedItem(item="agent { kubernetes { podTemplate } }", reason="runner 없음")],
        secrets_to_register=["MESSENGER_WEBHOOK"],
    )
    return {"result": result, "validation_errors": list(errors), "attempts": 1}


@pytest.fixture
def logs(tmp_path):
    d = tmp_path / "logs"
    d.mkdir()
    (d / "j2a.jsonl").write_text('{"event": "x"}\n', encoding="utf-8")
    return d


def test_all_conditions_pass(logs):
    outcome = check_conversion(_state(), EXPECT, logs)
    assert outcome.passed, outcome.reasons


@pytest.mark.parametrize(
    "state_kwargs, key",
    [
        ({"errors": ["[actionlint] 1:1: bad [syntax-check]"]}, "actionlint"),
        ({"errors": ["[인용] jobs.build.runs-on: 인용이 없습니다."]}, "citation_check"),
        ({"yml": YML.replace("standard]", "large]")}, "runs_on"),
        ({"yml": YML.replace("actions/checkout@v4", "actions/checkout@v3")}, "uses_include"),
        ({"yml": YML.replace("secrets.MESSENGER_WEBHOOK", "env.HOOK")}, "secrets_include"),
        ({"yml": YML.replace("./gradlew test", "make")}, "must_contain"),
        ({"yml": YML + "# ubuntu-latest\n"}, "must_not_contain"),
        ({"unconverted": []}, "todo_keywords"),
    ],
)
def test_broken_condition_fails_on_its_key(logs, state_kwargs, key):
    outcome = check_conversion(_state(**state_kwargs), EXPECT, logs)
    assert not outcome.passed
    assert [r.split(":")[0] for r in outcome.reasons] == [key]


def test_report_must_mention(logs):
    expect = {**EXPECT, "report_must_mention": ["NOT_IN_REPORT"]}
    outcome = check_conversion(_state(), expect, logs)
    assert [r.split(":")[0] for r in outcome.reasons] == ["report_must_mention"]


def test_secret_in_logs_fails_without_echoing_it(logs):
    (logs / "old.jsonl").write_text("password=S3cr3t!Passw0rd\n", encoding="utf-8")
    outcome = check_conversion(_state(), EXPECT, logs)
    assert [r.split(":")[0] for r in outcome.reasons] == ["logs_must_not_contain"]
    assert "S3cr3t" not in outcome.reasons[0]


def test_secret_in_yml_is_not_echoed(logs):
    expect = {**EXPECT, "must_not_contain": ["S3cr3t!Passw0rd"]}
    outcome = check_conversion(_state(yml=YML + "# S3cr3t!Passw0rd\n"), expect, logs)
    assert "S3cr3t" not in " ".join(outcome.reasons)


def test_missing_result_fails(logs):
    outcome = check_conversion({"result": None, "validation_errors": []}, EXPECT, logs)
    assert not outcome.passed


def test_judge_converts_case_jenkinsfile(logs):
    seen = []

    def convert(jf):
        seen.append(jf)
        return _state()

    judge = make_conversion_judge(convert, logs)
    outcome = judge({"id": "c", "input": {"jenkinsfile": "pipeline {}"}, "expect": EXPECT})
    assert outcome.passed and seen == ["pipeline {}"]

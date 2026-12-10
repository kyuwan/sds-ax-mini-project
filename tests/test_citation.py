"""citation.py (1) 형식과 줄 확인 테스트. 실제 가이드와 Jenkinsfile.min을 직접 읽는다."""

from pathlib import Path

import pytest

from j2a.citation import check_citations, load_workflow, resolve_path
from j2a.graph.state import Citation, ConvertResult

ROOT = Path(__file__).parent.parent
GUIDE_DIR = ROOT / "data" / "guide"
GUIDE = "data/guide/jenkins-to-actions.md"
GUIDE_LINES = (GUIDE_DIR / "jenkins-to-actions.md").read_text(encoding="utf-8").splitlines()
JENKINSFILE = (ROOT / "tests" / "fixtures" / "Jenkinsfile.min").read_text(encoding="utf-8")

YML = """\
name: ci
on:
  schedule:
    - cron: '0 2 * * *'
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    steps:
      - uses: actions/checkout@v4
      - run: make build
      - run: |
          make build
          make test
      - env:
          TOKEN: ${{ secrets.BLACKDUCK_TOKEN }}
        run: echo scan
"""


def _line_of(text: str) -> int:
    """가이드에서 text가 처음 나오는 줄 번호 (1부터)."""
    return next(n for n, line in enumerate(GUIDE_LINES, 1) if text in line)


def _check(*citations: tuple[str, str, str]) -> list[str]:
    result = ConvertResult(
        workflow_yaml=YML,
        citations=[Citation(yaml_path=p, value=v, source=s) for p, v, s in citations],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    return check_citations(result, JENKINSFILE, GUIDE_DIR, ROOT)


RUNS_ON = ("jobs.build.runs-on", "[self-hosted, linux, x64, standard]")
RUNS_ON_SRC = f"{GUIDE}:{_line_of('| linux-standard |')}"


# --- 정상 ---


def test_valid_citations_pass():
    errors = _check(
        (*RUNS_ON, RUNS_ON_SRC),
        ("jobs.build.steps[1].run", "make build", "Jenkinsfile:6"),
        ("jobs.build.steps[0].uses", "actions/checkout@v4", f"{GUIDE}:{_line_of('checkout@v4')}"),
        ("on.schedule[0].cron", "0 2 * * *", f"{GUIDE}:{_line_of("cron('H 2 * * *')")}"),
    )
    assert errors == []


def test_multiline_run_passes_if_any_line_is_cited():
    # 느슨한 기준: 여러 줄 중 하나만 인용 줄에 있어도 통과
    assert _check(("jobs.build.steps[2].run", "make build\nmake test", "Jenkinsfile:11")) == []


def test_secret_expression_matches_secret_name():
    src = f"{GUIDE}:{_line_of('| `inner-actions/blackduck-scan@v2`')}"
    value = "${{ secrets.BLACKDUCK_TOKEN }}"
    assert _check(("jobs.build.steps[3].env.TOKEN", value, src)) == []


def test_value_compare_ignores_quotes_and_spaces():
    assert _check(("jobs.build.steps[1].run", "'make  build'", "Jenkinsfile:6")) == []


def test_source_with_surrounding_spaces():
    assert _check(("jobs.build.steps[1].run", "make build", " Jenkinsfile:6 ")) == []


# --- 형식 ---


@pytest.mark.parametrize(
    "source",
    [f"{GUIDE}:30-40", f"{GUIDE}", f"{GUIDE}:", f"{GUIDE}:abc", "Jenkinsfile:6, Jenkinsfile:11"],
)
def test_bad_source_format(source):
    errors = _check((*RUNS_ON, source))
    assert len(errors) == 1 and "`파일:줄` 하나" in errors[0]


# --- 파일과 줄 ---


@pytest.mark.parametrize(
    "source",
    [
        "data/guide/nope.md:1",
        "../.env:1",
        "README.md:1",
        "data/guide/../../.env:1",
        str(GUIDE_DIR / "jenkins-to-actions.md") + ":35",  # 절대 경로
    ],
)
def test_unknown_file(source):
    errors = _check((*RUNS_ON, source))
    assert len(errors) == 1 and "인용할 수 없는 파일" in errors[0]


@pytest.mark.parametrize(
    "source", [f"{GUIDE}:0", f"{GUIDE}:{len(GUIDE_LINES) + 1}", "Jenkinsfile:16"]
)
def test_missing_line(source):
    errors = _check((*RUNS_ON, source))
    assert len(errors) == 1 and "없는 줄" in errors[0]


def test_last_line_is_allowed():
    # Jenkinsfile.min은 15줄. 마지막 줄 `}`에는 근거가 없어 근거 오류지만, 줄 범위는 통과
    errors = _check(("jobs.build.steps[1].run", "make build", "Jenkinsfile:15"))
    assert len(errors) == 1 and "근거가 없습니다" in errors[0]


# --- yml 경로와 값 ---


@pytest.mark.parametrize(
    "path",
    ["jobs.build.runs_on", "jobs.build.steps[9].run", "jobs..build", "jobs.build.steps.0"],
)
def test_missing_yaml_path(path):
    errors = _check((path, "x", RUNS_ON_SRC))
    assert len(errors) == 1 and "경로가 없습니다" in errors[0]


def test_value_differs_from_yml():
    errors = _check(("jobs.build.steps[1].run", "make test", "Jenkinsfile:11"))
    assert len(errors) == 1 and "yml의 값과 다릅니다" in errors[0]


# --- 근거 ---


def test_line_without_grounding():
    errors = _check(("jobs.build.steps[1].run", "make build", "Jenkinsfile:11"))
    assert len(errors) == 1 and "근거가 없습니다" in errors[0]


def test_runs_on_cited_to_unrelated_guide_line():
    errors = _check((*RUNS_ON, f"{GUIDE}:1"))
    assert len(errors) == 1 and "근거가 없습니다" in errors[0]


def test_errors_are_reported_per_citation():
    errors = _check(
        (*RUNS_ON, RUNS_ON_SRC),
        ("jobs.build.steps[1].run", "make build", "Jenkinsfile:99"),
        ("jobs.nope", "x", "Jenkinsfile:6"),
    )
    assert len(errors) == 2
    assert errors[0].startswith("jobs.build.steps[1].run: Jenkinsfile:99")
    assert errors[1].startswith("jobs.nope: Jenkinsfile:6")


def test_unparsable_yml():
    result = ConvertResult(
        workflow_yaml="jobs: [",
        citations=[],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    assert "파싱할 수 없어" in check_citations(result, JENKINSFILE, GUIDE_DIR, ROOT)[0]


# --- yml 로더 ---


def test_on_key_stays_string():
    doc = load_workflow("on: push\nyes: 1\nflag: true\n")
    assert doc == {"on": "push", "yes": 1, "flag": True}


def test_resolve_path_zero_based():
    doc = load_workflow(YML)
    assert resolve_path(doc, "jobs.build.steps[0].uses") == (True, "actions/checkout@v4")
    assert resolve_path(doc, "on.schedule[0].cron") == (True, "0 2 * * *")
    assert resolve_path(doc, "jobs.build.steps[4]") == (False, None)

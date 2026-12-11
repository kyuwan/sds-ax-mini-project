"""citation.py 테스트.

(1) 형식·줄·근거, (2) 필드별 규칙. 실제 가이드와 Jenkinsfile.min을 직접 읽는다."""

import json
from pathlib import Path

import pytest

from j2a.citation import (
    check_citation_lines,
    check_citations,
    load_workflow,
    resolve_path,
)
from j2a.graph.state import Citation, ConvertResult
from j2a.masking import mask

ROOT = Path(__file__).parent.parent
GUIDE_DIR = ROOT / "data" / "guide"
GUIDE = "data/guide/jenkins-to-actions.md"
GUIDE_LINES = (GUIDE_DIR / "jenkins-to-actions.md").read_text(encoding="utf-8").splitlines()
JENKINSFILE = (ROOT / "tests" / "fixtures" / "Jenkinsfile.min").read_text(encoding="utf-8")

YML = """\
name: ci
on:
  schedule:
    - cron: '0 17 * * *'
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
    return check_citation_lines(result, JENKINSFILE, GUIDE_DIR, ROOT)


RUNS_ON = ("jobs.build.runs-on", "[self-hosted, linux, x64, standard]")
RUNS_ON_SRC = f"{GUIDE}:{_line_of('| linux-standard |')}"


# --- 정상 ---


def test_valid_citations_pass():
    errors = _check(
        (*RUNS_ON, RUNS_ON_SRC),
        ("jobs.build.steps[1].run", "make build", "Jenkinsfile:6"),
        ("jobs.build.steps[0].uses", "actions/checkout@v4", f"{GUIDE}:{_line_of('checkout@v4')}"),
        ("on.schedule[0].cron", "0 17 * * *", f"{GUIDE}:{_line_of("cron('H 2 * * *')")}"),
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
    assert resolve_path(doc, "on.schedule[0].cron") == (True, "0 17 * * *")
    assert resolve_path(doc, "jobs.build.steps[4]") == (False, None)


# === (2) 필드별 규칙 (T18) ====================================================

from j2a.citation import common_secrets, default_lines, derived_secrets  # noqa: E402

JENKINS_T18 = """\
pipeline {
  agent { label 'linux' }
  options { timeout(time: 30, unit: 'MINUTES') }
  stages {
    stage('Build') {
      steps {
        sh 'make build'
        withCredentials([usernamePassword(credentialsId: 'nexus-deploy')]) {
          sh 'curl -u "$U" x'
        }
      }
    }
  }
}
"""

YML_T18 = """\
name: ci
on:
  push:
    branches: [main]
  pull_request:
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    timeout-minutes: 30
    concurrency:
      group: ${{ github.workflow }}-${{ github.ref }}
    steps:
      - uses: actions/checkout@v4
      - name: Build
        run: make build
      - env:
          U: ${{ secrets.NEXUS_DEPLOY_USERNAME }}
          T: ${{ secrets.BLACKDUCK_TOKEN }}
          GT: ${{ secrets.GITHUB_TOKEN }}
        run: curl -u "$U" x
"""


def _line_after(heading: str, text: str) -> int:
    """heading 줄 다음에서 text가 처음 나오는 가이드 줄 번호."""
    start = _line_of(heading)
    return next(n for n, line in enumerate(GUIDE_LINES, 1) if n > start and text in line)


def _g(line: int) -> str:
    return f"{GUIDE}:{line}"


CITES_T18 = {
    "on.push.branches": ("[main]", _g(_line_after("## 15.", "branches: [main]"))),
    "on.pull_request": ("", _g(_line_after("## 15.", "pull_request:"))),
    "jobs.build.runs-on": ("[self-hosted, linux, x64, standard]", RUNS_ON_SRC),
    "jobs.build.timeout-minutes": ("30", "Jenkinsfile:3"),
    "jobs.build.steps[0].uses": ("actions/checkout@v4", _g(_line_of("| `actions/checkout@v4`"))),
    "jobs.build.steps[1].name": ("Build", "Jenkinsfile:5"),
    "jobs.build.steps[1].run": ("make build", "Jenkinsfile:7"),
    "jobs.build.steps[2].env.U": (
        "${{ secrets.NEXUS_DEPLOY_USERNAME }}",
        _g(_line_of("`credentialsId`를 대문자로")),
    ),
    "jobs.build.steps[2].env.T": (
        "${{ secrets.BLACKDUCK_TOKEN }}",
        _g(_line_after("### 공용 secret", "| `BLACKDUCK_TOKEN`")),
    ),
    "jobs.build.steps[2].run": ('curl -u "$U" x', "Jenkinsfile:9"),
}


def _rules(yml: str = YML_T18, changes: dict | None = None, drop: tuple = ()) -> list[str]:
    cites = {**CITES_T18, **(changes or {})}
    result = ConvertResult(
        workflow_yaml=yml,
        citations=[
            Citation(yaml_path=p, value=v, source=s) for p, (v, s) in cites.items() if p not in drop
        ],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    return check_citations(
        result, JENKINS_T18, GUIDE_DIR, ROOT, ROOT / "data/actions_allowlist.yaml"
    )


def test_fully_cited_workflow_passes():
    assert _rules() == []


# --- 인용 누락 ---


def test_missing_citation_is_reported_per_value():
    errors = _rules(drop=("jobs.build.timeout-minutes", "jobs.build.steps[1].name"))
    assert errors == [
        "jobs.build.timeout-minutes: 인용이 없습니다. 이 값의 근거 `파일:줄`을 인용하세요.",
        "jobs.build.steps[1].name: 인용이 없습니다. 이 값의 근거 `파일:줄`을 인용하세요.",
    ]


def test_scalar_list_element_cited_directly():
    changes = {"jobs.build.runs-on[1]": ("linux", RUNS_ON_SRC)}
    errors = _rules(changes=changes, drop=("jobs.build.runs-on",))
    # 원소 하나만 인용하면 나머지 원소는 누락
    assert len(errors) == 3
    assert all("jobs.build.runs-on[" in e and "인용이 없습니다" in e for e in errors)


def test_null_value_accepts_null_text():
    changes = {"on.pull_request": ("null", CITES_T18["on.pull_request"][1])}
    assert _rules(changes=changes) == []


# --- 예외 ---


def test_exempt_values_need_no_citation():
    # concurrency.group(github.*), env.GT(GITHUB_TOKEN), 최상위 name은 CITES_T18에 없다
    assert not any("concurrency" in e or "env.GT" in e or e.startswith("name:") for e in _rules())


def test_github_expression_with_literal_is_not_exempt():
    yml = YML_T18.replace("${{ github.workflow }}-${{ github.ref }}", "${{ github.ref }}-build")
    errors = _rules(yml=yml)
    assert errors == [
        "jobs.build.concurrency.group: 인용이 없습니다. 이 값의 근거 `파일:줄`을 인용하세요."
    ]


# --- runs-on ---


def test_runs_on_with_only_jenkinsfile_citation_fails():
    value = CITES_T18["jobs.build.runs-on"][0]
    errors = _rules(changes={"jobs.build.runs-on": (value, "Jenkinsfile:2")})
    # 스칼라 목록의 원소마다 오류
    assert errors == [
        f"jobs.build.runs-on[{i}]: `runs-on`은 사내 가이드 줄을 인용해야 합니다 "
        "(Jenkinsfile 줄은 근거로 세지 않습니다)."
        for i in range(4)
    ]


def test_runs_on_is_lenient():
    # 라벨이 빠져도 가이드 줄에 하나라도 있으면 통과 (느슨한 기준)
    yml = YML_T18.replace("[self-hosted, linux, x64, standard]", "[self-hosted, linux]")
    changes = {"jobs.build.runs-on": ("[self-hosted, linux]", RUNS_ON_SRC)}
    assert _rules(yml=yml, changes=changes) == []


def test_runs_on_with_guide_and_jenkinsfile_citations():
    cites = CITES_T18.copy()
    result = ConvertResult(
        workflow_yaml=YML_T18,
        citations=[Citation(yaml_path=p, value=v, source=s) for p, (v, s) in cites.items()]
        + [
            Citation(
                yaml_path="jobs.build.runs-on",
                value=cites["jobs.build.runs-on"][0],
                source="Jenkinsfile:2",
            )
        ],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    assert (
        check_citations(result, JENKINS_T18, GUIDE_DIR, ROOT, ROOT / "data/actions_allowlist.yaml")
        == []
    )


# --- uses ---


@pytest.mark.parametrize("uses", ["actions/checkout@v3", "evil/action@v1"])
def test_uses_not_in_allowlist(uses):
    yml = YML_T18.replace("actions/checkout@v4", uses)
    changes = {"jobs.build.steps[0].uses": (uses, CITES_T18["jobs.build.steps[0].uses"][1])}
    errors = _rules(yml=yml, changes=changes)
    assert any("allowlist에 없습니다" in e and uses in e for e in errors)


# --- secrets ---


def test_unknown_secret_name_fails():
    yml = YML_T18.replace("NEXUS_DEPLOY_USERNAME", "MY_SECRET")
    changes = {
        "jobs.build.steps[2].env.U": (
            "${{ secrets.MY_SECRET }}",
            CITES_T18["jobs.build.steps[2].env.U"][1],
        )
    }
    errors = _rules(yml=yml, changes=changes)
    assert len(errors) == 1 and "'MY_SECRET'" in errors[0]


def test_secret_without_guide_citation_fails():
    changes = {
        "jobs.build.steps[2].env.U": ("${{ secrets.NEXUS_DEPLOY_USERNAME }}", "Jenkinsfile:8")
    }
    errors = _rules(changes=changes)
    assert errors == [
        "jobs.build.steps[2].env.U: secret 참조는 사내 가이드 줄(11절 이름 규칙)을 인용해야 합니다."
    ]


# --- run ---


def test_run_cited_to_unrelated_guide_line_fails_grounding_only():
    changes = {"jobs.build.steps[1].run": ("make build", _g(_line_of("## 12.")))}
    errors = _rules(changes=changes)
    assert len(errors) == 1 and "근거가 없습니다" in errors[0]


def test_run_cited_to_guide_line_passes():
    # run은 가이드 줄 인용도 허용한다 (기본값 규칙을 적용하지 않음)
    yml = YML_T18.replace("run: make build", "run: base64 -d")
    changes = {"jobs.build.steps[1].run": ("base64 -d", _g(_line_of("base64 -d")))}
    assert _rules(yml=yml, changes=changes) == []


# --- 그 밖의 필드 ---


def test_other_field_with_non_default_guide_line_fails():
    line = _line_of("timeout-minutes: 30")  # 9절 매핑 표 (기본값 아님)
    errors = _rules(changes={"jobs.build.timeout-minutes": ("30", _g(line))})
    assert len(errors) == 1
    assert errors[0].startswith(
        'jobs.build.timeout-minutes: Jenkinsfile에 없는 값은 가이드에 "기본값"으로 적힌 것만 '
        "쓸 수 있습니다. 값이 나온 Jenkinsfile 줄이나 가이드의 기본값 줄을 인용하세요."
    )
    # 가이드 줄만 인용한 경우: 가이드 줄은 두고 원본 줄을 함께 인용하라고 안내한다 (T41k)
    assert "가이드 줄만 인용했습니다" in errors[0]
    assert "그 요소가 있는 원본 줄을 함께 인용하세요" in errors[0]


def test_other_field_with_jenkinsfile_and_guide_rule_line_passes():
    # 출처는 Jenkinsfile, 근거는 가이드 규칙 줄 (경로 단위 근거 검사)
    yml = YML_T18.replace(
        "    timeout-minutes: 30\n", "    timeout-minutes: 30\n    cancel: false\n"
    )
    result = ConvertResult(
        workflow_yaml=yml,
        citations=[Citation(yaml_path=p, value=v, source=s) for p, (v, s) in CITES_T18.items()]
        + [
            Citation(yaml_path="jobs.build.cancel", value="false", source="Jenkinsfile:3"),
            Citation(
                yaml_path="jobs.build.cancel",
                value="false",
                source=_g(_line_of("cancel-in-progress: false")),
            ),
        ],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    assert (
        check_citations(result, JENKINS_T18, GUIDE_DIR, ROOT, ROOT / "data/actions_allowlist.yaml")
        == []
    )


# --- 가이드에서 읽는 값 ---


def test_default_lines_cover_trigger_default_block():
    defaults = default_lines(GUIDE_LINES)
    assert _line_after("## 15.", "branches: [main]") in defaults
    assert _line_after("## 15.", "pull_request:") in defaults
    assert _line_of("| `agent any` |") in defaults  # "기본값 (2절)"
    assert _line_of("timeout-minutes: 30") not in defaults
    assert _line_of("## 16.") not in defaults


def test_common_secrets_from_guide():
    assert common_secrets(GUIDE_LINES) == {
        "BLACKDUCK_TOKEN",
        "SONAR_TOKEN",
        "NEXUS_USERNAME",
        "NEXUS_PASSWORD",
        "REGISTRY_USERNAME",
        "REGISTRY_PASSWORD",
        "MESSENGER_WEBHOOK",
    }


def test_derived_secrets_follow_naming_rule():
    names = derived_secrets("credentialsId: 'nexus-deploy'\nX = credentials(\"kube.config\")")
    assert {"NEXUS_DEPLOY", "NEXUS_DEPLOY_USERNAME", "NEXUS_DEPLOY_PASSWORD"} <= names
    assert {"KUBE_CONFIG_B64", "KUBE_CONFIG_USR", "KUBE_CONFIG_PSW"} <= names
    assert "NEXUS" not in names


# --- run 토큰 출처 (느슨한 근거) ------------------------------------------------

SECRET_JENKINSFILE = mask(
    (ROOT / "tests" / "fixtures" / "Jenkinsfile.secret").read_text(encoding="utf-8")
)


def _check_run(run: str, *sources: str, jenkinsfile: str = JENKINSFILE) -> list[str]:
    path = "jobs.build.steps[0].run"
    result = ConvertResult(
        workflow_yaml=f"jobs:\n  build:\n    steps:\n      - run: {json.dumps(run)}\n",
        citations=[Citation(yaml_path=path, value=run, source=s) for s in sources],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    return check_citation_lines(result, jenkinsfile, GUIDE_DIR, ROOT)


def test_run_with_removed_url_credentials_passes():
    # 마스킹된 URL 인증정보(***:***@)를 지운 명령: 단어는 모두 원본 줄에 있다
    run = 'curl -u "$U:$P" -T build/app.jar https://nexus.example.com/repo/'
    assert _check_run(run, "Jenkinsfile:18", jenkinsfile=SECRET_JENKINSFILE) == []


def test_run_combining_cited_lines_passes():
    assert _check_run("make build && make test", "Jenkinsfile:6", "Jenkinsfile:11") == []


def test_run_with_new_word_fails():
    errors = _check_run("make build && rm -rf dist", "Jenkinsfile:6")
    assert len(errors) == 1
    assert "근거가 없습니다" in errors[0] and "'rm, rf, dist'" in errors[0]


def test_run_tokens_ignore_secret_and_github_expressions():
    run = "make build ${{ secrets.API_TOKEN }} ${{ github.sha }}"
    assert _check_run(run, "Jenkinsfile:6") == []


# --- T41d: 이스케이프가 한 번 더 된 여러 줄 값, needs 면제 ---


def test_double_escaped_multiline_value_matches():
    # LLM이 여러 줄 값을 JSON 이스케이프를 한 번 더 해서 내도 같은 값으로 본다
    value = json.dumps("make build\nmake test")[1:-1]
    assert "\n" not in value and "\\n" in value  # 줄바꿈이 역슬래시와 n 두 글자로 바뀜
    assert _check(("jobs.build.steps[2].run", value, "Jenkinsfile:11")) == []


def test_escaped_value_that_differs_still_fails():
    value = json.dumps("make build\nmake deploy")[1:-1]
    errors = _check(("jobs.build.steps[2].run", value, "Jenkinsfile:11"))
    assert len(errors) == 1 and "yml의 값과 다릅니다" in errors[0]


YML_NEEDS = (
    YML_T18
    + """\
  notify:
    needs: [build]
    runs-on: [self-hosted, linux, x64, standard]
    steps:
      - run: make build
"""
)
NEEDS_CITES = {
    "jobs.notify.runs-on": CITES_T18["jobs.build.runs-on"],
    "jobs.notify.steps[0].run": CITES_T18["jobs.build.steps[1].run"],
}


def test_needs_to_job_in_same_yml_needs_no_citation():
    assert _rules(yml=YML_NEEDS, changes=NEEDS_CITES) == []


def test_needs_with_unrelated_citation_is_not_an_error():
    changes = {**NEEDS_CITES, "jobs.notify.needs[0]": ("build", _g(_line_of("## 12.")))}
    assert _rules(yml=YML_NEEDS, changes=changes) == []


def test_needs_scalar_to_job_passes():
    yml = YML_NEEDS.replace("needs: [build]", "needs: build")
    assert _rules(yml=yml, changes=NEEDS_CITES) == []


def test_needs_to_unknown_job_still_needs_citation():
    yml = YML_NEEDS.replace("needs: [build]", "needs: [deploy]")
    errors = _rules(yml=yml, changes=NEEDS_CITES)
    assert errors == ["jobs.notify.needs[0]: 인용이 없습니다. 이 값의 근거 `파일:줄`을 인용하세요."]

"""T41g 인용 검사 보강 테스트: 번호 밀림 보정, 블록 표기, timeout 단위, 17절 변수 치환."""

from pathlib import Path

from j2a.citation import (
    builtin_vars,
    check_citation_lines,
    load_workflow,
    reanchor_citations,
)
from j2a.graph.state import Citation, ConvertResult

ROOT = Path(__file__).parent.parent
GUIDE_DIR = ROOT / "data" / "guide"
GUIDE = "data/guide/jenkins-to-actions.md"
GUIDE_LINES = (GUIDE_DIR / "jenkins-to-actions.md").read_text(encoding="utf-8").splitlines()

JENKINSFILE = """\
pipeline {
  options { timeout(time: 1, unit: 'HOURS') }
  environment { GRADLE_USER_HOME = "${WORKSPACE}/.gradle" }
  stages {
    stage('Build') { steps { sh './gradlew build' } }
    stage('Test') { steps { sh './gradlew test' } }
  }
  post { success { mail subject: "OK: ${env.JOB_NAME} [${env.BUILD_NUMBER}]" } }
  // 이미지 태그 docker build -t app:${BUILD_NUMBER} .
}
"""

YML = """\
on: push
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    timeout-minutes: 60
    env:
      GRADLE_USER_HOME: ${{ github.workspace }}/.gradle
    steps:
      - uses: actions/checkout@v4
      - name: Build
        run: ./gradlew build
      - name: Test
        run: ./gradlew test
      - uses: inner-actions/notify-mail@v1
        with:
          subject: "OK: ${{ github.workflow }} [${{ github.run_number }}]"
      - run: docker build -t app:$GITHUB_RUN_NUMBER .
"""


def _line_of(text: str) -> int:
    return next(n for n, line in enumerate(GUIDE_LINES, 1) if text in line)


def _check(*citations, yml=YML):
    result = ConvertResult(
        workflow_yaml=yml,
        citations=[Citation(yaml_path=p, value=v, source=s) for p, v, s in citations],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    return check_citation_lines(result, JENKINSFILE, GUIDE_DIR, ROOT)


# --- 번호 밀림 보정 ---


def test_shifted_step_index_is_reanchored_to_nearest_same_value():
    doc = load_workflow(YML)
    cites = [Citation(yaml_path="jobs.build.steps[3].run", value="./gradlew test", source="x:1")]
    fixed = reanchor_citations(cites, doc)
    assert fixed[0].yaml_path == "jobs.build.steps[2].run"


def test_reanchor_keeps_citation_when_value_is_nowhere():
    doc = load_workflow(YML)
    cites = [Citation(yaml_path="jobs.build.steps[3].run", value="make nothing", source="x:1")]
    assert reanchor_citations(cites, doc) == cites


def test_shifted_citations_pass_evidence_check():
    errors = _check(
        ("jobs.build.steps[2].name", "Build", "Jenkinsfile:5"),
        ("jobs.build.steps[2].run", "./gradlew build", "Jenkinsfile:5"),
        ("jobs.build.steps[3].name", "Test", "Jenkinsfile:6"),
    )
    assert errors == []


def test_reanchored_citation_still_needs_evidence():
    errors = _check(("jobs.build.steps[3].run", "./gradlew build", "Jenkinsfile:6"))
    assert len(errors) == 1 and "steps[1].run" in errors[0]


# --- 블록 표기 ---


def test_block_indicator_in_value_is_ignored():
    yml = YML.replace(
        "        run: ./gradlew build\n", "        run: |\n          ./gradlew build\n"
    )
    assert _check(("jobs.build.steps[1].run", "|\n./gradlew build", "Jenkinsfile:5"), yml=yml) == []


# --- timeout 단위 ---


def test_timeout_hours_converted_to_minutes():
    guide = f"{GUIDE}:{_line_of('options { timeout(time: 30')}"
    errors = _check(
        ("jobs.build.timeout-minutes", "60", "Jenkinsfile:2"),
        ("jobs.build.timeout-minutes", "60", guide),
    )
    assert errors == []


def test_timeout_wrong_conversion_fails():
    yml = YML.replace("timeout-minutes: 60", "timeout-minutes: 90")
    assert _check(("jobs.build.timeout-minutes", "90", "Jenkinsfile:2"), yml=yml)


# --- 17절 변수 치환 ---


def test_builtin_vars_table_is_parsed():
    rows = {names[0]: expr for expr, names, _ in builtin_vars(GUIDE_LINES)}
    assert rows["BUILD_NUMBER"] == "${{ github.run_number }}"
    assert rows["WORKSPACE"] == "${{ github.workspace }}"
    assert "BUILD_URL" in rows


def test_jenkins_variable_substituted_value_passes():
    errors = _check(
        ("jobs.build.env.GRADLE_USER_HOME", "${{ github.workspace }}/.gradle", "Jenkinsfile:3"),
        (
            "jobs.build.steps[3].with.subject",
            "OK: ${{ github.workflow }} [${{ github.run_number }}]",
            "Jenkinsfile:8",
        ),
    )
    assert errors == []


def test_substitution_needs_matching_variable():
    yml = YML.replace("${{ github.workspace }}/.gradle", "${{ github.sha }}/.gradle")
    errors = _check(
        ("jobs.build.env.GRADLE_USER_HOME", "${{ github.sha }}/.gradle", "Jenkinsfile:3"), yml=yml
    )
    assert len(errors) == 1


def test_run_shell_variable_for_cited_jenkins_variable_passes():
    errors = _check(
        ("jobs.build.steps[4].run", "docker build -t app:$GITHUB_RUN_NUMBER .", "Jenkinsfile:9")
    )
    assert errors == []


def test_run_shell_variable_without_jenkins_variable_fails():
    errors = _check(
        ("jobs.build.steps[4].run", "docker build -t app:$GITHUB_RUN_NUMBER .", "Jenkinsfile:5")
    )
    assert errors and "GITHUB_RUN_NUMBER" in errors[0]


# --- 최상위 name ---


def test_top_level_name_is_not_evidence_checked():
    yml = "name: anything\n" + YML
    assert _check(("name", "anything", "Jenkinsfile:1"), yml=yml) == []


# --- cron KST → UTC (가이드 18절) ---

CRON_JENKINSFILE_LINE = "  triggers { cron('H 3 * * 1-5') }"


def _cron_check(value: str, *sources: str):
    jenkinsfile = JENKINSFILE.replace("  stages {\n", CRON_JENKINSFILE_LINE + "\n  stages {\n", 1)
    yml = YML.replace("on: push\n", f"on:\n  schedule:\n    - cron: '{value}'\n", 1)
    result = ConvertResult(
        workflow_yaml=yml,
        citations=[
            Citation(yaml_path="on.schedule[0].cron", value=value, source=s) for s in sources
        ],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    return [
        e for e in check_citation_lines(result, jenkinsfile, GUIDE_DIR, ROOT) if "on.schedule" in e
    ]


def test_cron_converted_to_utc_passes():
    # KST 평일 3시 = UTC 전날 18시, 요일 일~목
    guide = f"{GUIDE}:{_line_of("| `cron('<값>')`")}"
    assert _cron_check("0 18 * * 0-4", "Jenkinsfile:4", guide) == []
    assert _cron_check("0 18 * * 0,1,2,3,4", "Jenkinsfile:4", guide) == []


def test_cron_without_timezone_change_fails():
    guide = f"{GUIDE}:{_line_of('triggers { cron(')}"
    assert _cron_check("0 3 * * 1-5", "Jenkinsfile:4", guide)


def test_cron_guide_line_alone_fails():
    guide = f"{GUIDE}:{_line_of('triggers { cron(')}"
    assert _cron_check("0 3 * * 1-5", guide)


# --- 원본 줄만 인용했을 때 가이드 줄 안내 ---

_IF_YML = """\
on: push
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    steps:
      - if: success()
        run: echo ok
"""


def test_origin_only_citation_error_points_to_guide_line():
    errors = _check(("jobs.build.steps[0].if", "success()", "Jenkinsfile:9"), yml=_IF_YML)
    msg = next(e for e in errors if "steps[0].if" in e)
    assert "원본 줄만 인용했습니다" in msg
    line = _line_of("`post { success { } }`")
    assert f"{GUIDE}:{line}" in msg


def test_origin_and_guide_citation_passes_without_hint():
    line = _line_of("`post { success { } }`")
    errors = _check(
        ("jobs.build.steps[0].if", "success()", "Jenkinsfile:9"),
        ("jobs.build.steps[0].if", "success()", f"{GUIDE}:{line}"),
        yml=_IF_YML,
    )
    assert not [e for e in errors if "steps[0].if" in e]


_SHELL_YML = """\
on: push
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    steps:
      - run: make
        shell: cmd
"""


def test_hint_prefers_field_value_line_over_bare_value():
    # `cmd`만 찾으면 `sh 'cmd'` 줄이 먼저 나온다. `shell: cmd`가 있는 bat 줄을 알려 줘야 한다
    errors = _check(("jobs.build.steps[0].shell", "cmd", "Jenkinsfile:5"), yml=_SHELL_YML)
    msg = next(e for e in errors if "steps[0].shell" in e)
    hinted = msg.split("가이드 줄:")[-1]
    assert f"{GUIDE}:{_line_of('| `bat ')}" in hinted
    sh_line = _line_of("| `steps { sh ")
    assert f"{GUIDE}:{sh_line}" not in hinted

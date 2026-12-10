"""인용 검사기의 가이드 `<자리표시자>` 치환 규칙 테스트 (SERVICE.md 6.1절).

실제 가이드 줄(`when { branch '<브랜치>' }`, `when { environment ... }`)을 직접 읽는다."""

from pathlib import Path

from j2a.citation import _guide_templates, check_citation_lines, check_citations
from j2a.graph.state import Citation, ConvertResult

ROOT = Path(__file__).parent.parent
GUIDE_DIR = ROOT / "data" / "guide"
GUIDE = "data/guide/jenkins-to-actions.md"
GUIDE_LINES = (GUIDE_DIR / "jenkins-to-actions.md").read_text(encoding="utf-8").splitlines()

JENKINSFILE = """\
pipeline {
    agent { label 'linux' }
    stages {
        stage('Release') {
            when {
                branch "master"
                environment name: "IS_NEW_VERSION", value: "YES"
            }
            steps { sh 'make release' }
        }
    }
}
"""
BRANCH_LINE = "Jenkinsfile:6"
ENV_LINE = "Jenkinsfile:7"


def _line_of(text: str) -> int:
    return next(n for n, line in enumerate(GUIDE_LINES, 1) if text in line)


BRANCH_RULE = f"{GUIDE}:{_line_of('`when { branch')}"
ENV_RULE = f"{GUIDE}:{_line_of('`when { environment')}"


def _yml(condition: str) -> str:
    return f"""\
name: ci
on: push
jobs:
  release:
    runs-on: [self-hosted, linux, x64, standard]
    steps:
      - if: {condition}
        run: make release
"""


def _result(condition: str, *sources: str) -> ConvertResult:
    return ConvertResult(
        workflow_yaml=_yml(condition),
        citations=[
            Citation(yaml_path="jobs.release.steps[0].if", value=condition, source=s)
            for s in sources
        ],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )


def _errors(condition: str, *sources: str, jenkinsfile: str = JENKINSFILE) -> list[str]:
    result = _result(condition, *sources)
    return check_citation_lines(result, jenkinsfile, GUIDE_DIR, ROOT)


BRANCH = "github.ref == 'refs/heads/master'"
BOTH = "github.ref == 'refs/heads/master' && env.IS_NEW_VERSION == 'YES'"


def test_guide_rows_have_placeholders():
    branch = _guide_templates(GUIDE_LINES[int(BRANCH_RULE.rsplit(":", 1)[1]) - 1])
    env = _guide_templates(GUIDE_LINES[int(ENV_RULE.rsplit(":", 1)[1]) - 1])
    # 표의 첫 칸(Jenkins 쪽)은 틀로 쓰지 않는다
    assert len(branch) == 1 and len(env) == 1
    assert branch[0].fullmatch("github.ref == refs/heads/master")


def test_branch_placeholder_filled_from_jenkinsfile_passes():
    assert _errors(BRANCH, BRANCH_RULE, BRANCH_LINE) == []


def test_branch_placeholder_needs_origin_citation():
    errors = _errors(BRANCH, BRANCH_RULE)
    assert len(errors) == 1 and "자리표시자" in errors[0]


def test_branch_value_not_in_cited_origin_line_fails():
    assert _errors("github.ref == 'refs/heads/develop'", BRANCH_RULE, BRANCH_LINE)


def test_placeholder_value_matches_whole_word_only():
    jf = JENKINSFILE.replace('branch "master"', 'branch "mastery"')
    assert _errors(BRANCH, BRANCH_RULE, BRANCH_LINE, jenkinsfile=jf)


def test_compound_condition_with_rule_for_each_part_passes():
    assert _errors(BOTH, BRANCH_RULE, ENV_RULE, BRANCH_LINE, ENV_LINE) == []


def test_compound_condition_part_without_rule_fails():
    # environment 규칙 줄을 인용하지 않으면 두 번째 조건의 근거가 없다
    assert _errors(BOTH, BRANCH_RULE, BRANCH_LINE, ENV_LINE)


def test_compound_condition_with_invented_value_fails():
    cond = "github.ref == 'refs/heads/master' && env.IS_NEW_VERSION == 'NO'"
    assert _errors(cond, BRANCH_RULE, ENV_RULE, BRANCH_LINE, ENV_LINE)


def test_placeholder_rule_passes_field_rules():
    result = _result(BOTH, BRANCH_RULE, ENV_RULE, BRANCH_LINE, ENV_LINE)
    errors = check_citations(result, JENKINSFILE, GUIDE_DIR, ROOT)
    assert not [e for e in errors if e.startswith("jobs.release.steps[0].if")]

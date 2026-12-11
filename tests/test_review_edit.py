"""수정·거부 경로 테스트 (T35). 수정 검증, attempts 유지, 거부 시 GitHub 쓰기 0회."""

from fakes import FakeGitHub
from test_human_review import BRANCH, YML, PRRun

from j2a.citation import check_edited_workflow
from j2a.graph.nodes.human_review import REJECTED_MESSAGE
from j2a.graph.state import Citation, ConvertResult
from j2a.history import build_record
from j2a.tools.github_mcp import PUBLISH_WRITE_TOOLS

ALLOWED_USES = "inner-actions/setup-mirror@v1"
BROKEN = "# BROKEN"
SECRET = "supersecret123"


def lint(text):
    return ["3:1: 일부러 낸 오류 [syntax-check]"] if BROKEN in text else []


def edit(**fields):
    return {"decision": "edit", "reviewer": "tester", **fields}


def started(monkeypatch, **kwargs):
    run = PRRun(monkeypatch, lint=lint, **kwargs)
    run.start()
    return run


# --- check_edited_workflow ---------------------------------------------------


def result(yml, citations=()):
    return ConvertResult(
        workflow_yaml=yml,
        citations=list(citations),
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )


def test_unchanged_values_keep_citations_and_changed_are_edited():
    cites = [
        Citation(yaml_path="on", value="push", source="Jenkinsfile:1"),
        Citation(yaml_path="jobs.build.steps[0].run", value="make build", source="Jenkinsfile:6"),
    ]
    edited_yml = YML.replace("make build", "make all")
    errors, kept, edited = check_edited_workflow(result(edited_yml, cites), "pipeline {}")
    assert errors == []
    assert [c.yaml_path for c in kept] == ["on"]
    assert "jobs.build.steps[0].run" in edited
    assert any(p.startswith("jobs.build.runs-on") for p in edited)
    assert "on" not in edited


def test_uses_must_be_in_allowlist():
    yml = YML + f"      - uses: {ALLOWED_USES}\n      - uses: evil/steal@v1\n"
    errors, _, _ = check_edited_workflow(result(yml), "pipeline {}")
    assert len(errors) == 1
    assert "evil/steal@v1" in errors[0]


def test_secret_names_follow_rule():
    jenkinsfile = "withCredentials([string(credentialsId: 'deploy-key', variable: 'K')]) {}"
    yml = YML + (
        "      - run: echo ok\n        env:\n"
        "          A: ${{ secrets.DEPLOY_KEY }}\n"
        "          B: ${{ secrets.RANDOM_NAME }}\n"
        "          C: ${{ secrets.GITHUB_TOKEN }}\n"
    )
    errors, _, _ = check_edited_workflow(result(yml), jenkinsfile)
    assert len(errors) == 1
    assert "RANDOM_NAME" in errors[0]


def test_runs_on_must_be_guide_runner_label():
    yml = YML.replace("[self-hosted, linux, x64, standard]", "ubuntu-latest")
    errors, _, _ = check_edited_workflow(result(yml), "pipeline {}")
    assert len(errors) == 1
    assert "jobs.build.runs-on" in errors[0] and "ubuntu-latest" in errors[0]


def test_runs_on_other_guide_label_and_expression_pass():
    yml = YML.replace("standard]", "docker]")
    assert check_edited_workflow(result(yml), "pipeline {}")[0] == []
    yml = YML.replace("[self-hosted, linux, x64, standard]", "${{ matrix.runner }}")
    assert check_edited_workflow(result(yml), "pipeline {}")[0] == []


def test_runs_on_label_order_must_match():
    yml = YML.replace("[self-hosted, linux, x64, standard]", "[linux, self-hosted, x64, standard]")
    assert len(check_edited_workflow(result(yml), "pipeline {}")[0]) == 1


def test_unparsable_yaml_is_an_error():
    errors, kept, edited = check_edited_workflow(result("on: [push\n"), "pipeline {}")
    assert errors and kept == [] and edited == []


# --- 수정 경로 ---------------------------------------------------------------


def test_edit_yaml_passes_and_returns_to_review(monkeypatch):
    run = started(monkeypatch)
    calls = len(run.github.calls)
    attempts = run.state()["attempts"]
    new_yml = YML.replace("make build", "make all")

    run.resume(edit(yaml=new_yml))

    assert run.waiting()
    view = run.view()
    assert view["yaml"] == new_yml
    assert view["edit_errors"] == []
    assert "jobs.build.steps[0].run" in view["edited_paths"]
    assert "## 사람이 수정한 값" in view["report"]
    assert "수정 검증(actionlint" in view["report"]
    assert run.state()["attempts"] == attempts
    assert len(run.github.calls) == calls


def test_edit_failure_returns_with_errors_and_blocks_approval(monkeypatch):
    run = started(monkeypatch)
    attempts = run.state()["attempts"]

    run.resume(edit(yaml=YML + BROKEN + "\n"))

    assert run.waiting()
    view = run.view()
    assert any("[actionlint]" in e for e in view["edit_errors"])
    assert run.state()["attempts"] == attempts

    run.resume({"decision": "approve", "reviewer": "t", "yaml_sha256": view["yaml_sha256"]})
    assert run.waiting()
    assert "수정 검증을 통과하지 못한" in run.view()["notice"]
    assert not set(run.github.names) & set(PUBLISH_WRITE_TOOLS)


def test_edit_rule_error_then_fix(monkeypatch):
    run = started(monkeypatch)
    run.resume(edit(yaml=YML + "      - uses: evil/steal@v1\n"))
    assert any("[수정 검증]" in e for e in run.view()["edit_errors"])

    run.resume(edit(yaml=YML + f"      - uses: {ALLOWED_USES}\n"))
    view = run.view()
    assert view["edit_errors"] == []
    assert "jobs.build.steps[1].uses" in view["edited_paths"]


def test_edit_title_and_body_without_validation(monkeypatch):
    run = started(monkeypatch)
    calls = len(run.github.calls)

    run.resume(edit(title="ci: 새 제목", body=f"본문 token={SECRET}"))

    view = run.view()
    assert view["title"] == "ci: 새 제목"
    assert view["body"].startswith("본문")
    assert SECRET not in view["body"]
    assert view["edited_paths"] == []
    assert len(run.github.calls) == calls


def test_edited_yaml_is_masked(monkeypatch):
    run = started(monkeypatch)
    run.resume(edit(yaml=YML + f"      - run: echo password={SECRET}\n"))
    assert SECRET not in run.view()["yaml"]


def test_edit_name_rechecks_github(monkeypatch):
    run = started(monkeypatch)
    assert run.github.names == ["list_branches", "get_file_contents"]

    run.resume(edit(name="Deploy"))

    view = run.view()
    assert view["branch"] == "j2a/deploy-3f9a1c2e"
    assert view["path"] == ".github/workflows/deploy.yml"
    assert view["title"].endswith("(deploy)")
    assert run.github.names == ["list_branches", "get_file_contents"] * 2


def test_edit_name_to_taken_branch_fails(monkeypatch):
    github = FakeGitHub(branches=["main", "j2a/deploy-3f9a1c2e"])
    run = started(monkeypatch, github=github)
    out = run.resume(edit(name="deploy"))
    assert out["pr_status"] == "failed"
    assert "j2a/deploy-3f9a1c2e" in out["answer"]


def test_edit_invalid_name_returns_notice(monkeypatch):
    run = started(monkeypatch)
    run.resume(edit(name="배포"))
    assert run.waiting()
    assert "쓸 수 있는 글자" in run.view()["notice"]


# --- 거부 --------------------------------------------------------------------


def test_reject_ends_without_github_calls(monkeypatch):
    run = started(monkeypatch)
    calls = len(run.github.calls)

    out = run.resume({"decision": "reject", "reviewer": "tester"})

    assert "__interrupt__" not in out
    assert out["pr_status"] == "rejected"
    assert out["answer"] == REJECTED_MESSAGE
    assert out["review"]["decision"] == "reject"
    assert out["review"]["reviewer"] == "tester"
    assert out["review"]["approved_yaml_sha256"] is None
    assert len(run.github.calls) == calls
    assert not set(run.github.names) & set(PUBLISH_WRITE_TOOLS)
    assert run.graph.get_state(run.config).next == ()


def test_rejected_record_keeps_yaml_and_report(monkeypatch):
    run = started(monkeypatch)
    out = run.resume({"decision": "reject", "reviewer": "tester"})

    record = build_record(out, "Jenkinsfile", "cli")

    assert record["yaml"] == YML
    assert "# 변환 보고서" in record["report"]
    assert record["pr"]["status"] == "rejected"
    assert record["pr"]["decision"] == "reject"
    assert record["pr"]["branch"] == BRANCH
    assert record["pr"]["url"] is None

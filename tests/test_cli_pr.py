"""`j2a pr` 테스트 (T37). 가짜 Converter·검증·GitHub MCP와 임시 SqliteSaver를 쓴다.

결정은 사람이 입력하는 것처럼 표준 입력으로 넣는다. 승인을 건너뛰는 옵션은 없다.
"""

import uuid
from dataclasses import replace

import pytest
from fakes import FakeGitHub, fake_agent_model
from test_graph import search_internal_guide
from test_human_review import BRANCH, REQUEST_ID, YML, convert_reply
from typer.testing import CliRunner

from j2a.cli import app
from j2a.config import load_settings
from j2a.graph.agents.converter import build_converter
from j2a.graph.builder import build_graph as real_build_graph
from j2a.graph.checkpoint import open_checkpointer
from j2a.graph.nodes import validator as validator_mod
from j2a.history import list_records
from j2a.tools.github_mcp import ALLOWED_GITHUB_TOOLS, PUBLISH_TOOLS, REVIEW_READ_TOOLS

runner = CliRunner()
FIXTURE = "tests/fixtures/Jenkinsfile.min"
WRITES = ["create_branch", "create_or_update_file", "create_pull_request"]


@pytest.fixture
def pr_env(monkeypatch, tmp_path):
    """`j2a pr`이 가짜 의존성으로 돌도록 바꾼다. 설정의 checkpoint DB는 임시 경로다."""
    import j2a.cli as cli
    from j2a.graph import builder

    # 브랜치 이름이 정해지도록 요청 ID를 고정한다
    monkeypatch.setattr(builder.uuid, "uuid4", lambda: uuid.UUID(REQUEST_ID))
    settings = replace(
        load_settings(env_file="missing.env", environ={}),
        github_personal_access_token="test-github-token",
        github_tools=ALLOWED_GITHUB_TOOLS,
        github_mcp_server_path="bin/github-mcp-server",
        checkpoint_db=str(tmp_path / "checkpoints" / "j2a.sqlite"),
    )
    monkeypatch.setattr(type(settings), "require", lambda self, *groups: None)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "ensure_index_current", lambda *_: None)
    monkeypatch.setattr(validator_mod, "validate_workflow", lambda text: [])
    monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
    github = FakeGitHub()

    def build_graph(checkpointer=None):
        agent = build_converter(
            model=fake_agent_model([convert_reply(YML)] * 3), tools=[search_internal_guide]
        )
        return real_build_graph(
            converter_agent=agent,
            checkpointer=checkpointer,
            github_review=github.client(REVIEW_READ_TOOLS),
            github_publish=github.client(PUBLISH_TOOLS),
        )

    monkeypatch.setattr(cli, "build_graph", build_graph)
    return {"github": github, "settings": settings}


def run_pr(*args, input=""):
    return runner.invoke(app, ["pr", FIXTURE, "--repo", "octo/app", *args], input=input)


def test_approve_creates_pr(pr_env):
    result = run_pr("--reviewer", "kim", input="a\n")

    assert result.exit_code == 0, result.output
    assert "승인 화면" in result.output
    assert BRANCH in result.output
    assert REQUEST_ID in result.output
    assert "https://github.com/octo/app/pull/7" in result.output
    assert pr_env["github"].names == ["list_branches", "get_file_contents", *WRITES]
    record = list_records()[0]
    assert record["pr"]["status"] == "created"
    assert record["pr"]["reviewer"] == "kim"
    assert record["via"] == "cli"


def test_reject_writes_nothing_and_saves_locally(pr_env, tmp_path):
    out = tmp_path / "out" / "ci.yml"
    result = run_pr("-o", str(out), input="r\ny\n")

    assert result.exit_code == 0, result.output
    assert "PR을 만들지 않고" in result.output
    assert not set(pr_env["github"].names) & set(WRITES)
    assert out.read_text(encoding="utf-8") == YML
    assert (tmp_path / "out" / "ci.report.md").is_file()
    assert list_records()[0]["pr"]["status"] == "rejected"


def test_reject_needs_confirmation(pr_env):
    result = run_pr(input="r\nn\nr\ny\n")
    assert result.exit_code == 0
    assert result.output.count("승인 화면 ·") == 2


def test_invalid_choice_is_asked_again(pr_env):
    result = run_pr(input="x\nyes\nr\ny\n")
    assert result.exit_code == 0
    assert result.output.count("[a]승인 / [e]수정 / [r]거부") == 3


def test_edit_title_then_approve(pr_env):
    result = run_pr(input="e\n2\nci: 직접 고친 제목\na\n")

    assert result.exit_code == 0, result.output
    pr = dict(pr_env["github"].calls)["create_pull_request"]
    assert pr["title"] == "ci: 직접 고친 제목"


def test_edit_yaml_with_editor(pr_env, monkeypatch):
    import j2a.cli as cli

    new_yml = YML.replace("make build", "make all")
    monkeypatch.setattr(cli, "edit_text", lambda text, suffix: new_yml)

    result = run_pr(input="e\n1\na\n")

    assert result.exit_code == 0, result.output
    assert "사람이 수정한 값" in result.output
    commit = dict(pr_env["github"].calls)["create_or_update_file"]
    assert commit["content"] == new_yml


def test_overwrite_needs_confirmation(pr_env):
    pr_env["github"].files[("main", ".github/workflows/ci.yml")] = "a" * 40
    result = run_pr(input="a\nn\na\ny\n")

    assert result.exit_code == 0, result.output
    assert "기존 파일을 덮어씁니다" in result.output
    commit = dict(pr_env["github"].calls)["create_or_update_file"]
    assert commit["sha"] == "a" * 40


def test_leaving_keeps_request_waiting(pr_env):
    result = run_pr(input="")  # 입력 없이 끝남 (Ctrl+C와 같은 Abort)

    assert result.exit_code == 1
    assert "j2a resume" in result.output
    assert not set(pr_env["github"].names) & set(WRITES)
    with open_checkpointer(pr_env["settings"].checkpoint_db) as saver:
        assert saver.list(None)  # 승인 대기 상태가 DB에 남아 있다


def test_existing_branch_fails(pr_env):
    pr_env["github"].branches.append(BRANCH)
    result = run_pr(input="a\n")
    assert result.exit_code == 1
    assert "이미 있습니다" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--name", "배포"], "쓸 수 있는 글자"),
        (["--repo", "not-a-repo"], "owner/repo"),
    ],
)
def test_bad_input_fails_before_running(pr_env, args, message):
    result = runner.invoke(app, ["pr", FIXTURE, "--repo", "octo/app", *args], input="a\n")
    assert result.exit_code == 1
    assert message in result.output
    assert pr_env["github"].calls == []


def test_no_auto_approve_option():
    result = runner.invoke(app, ["pr", "--help"])
    assert "--yes" not in result.output
    assert "--auto" not in result.output


def test_edit_text_uses_editor_and_detects_no_change(monkeypatch):
    import subprocess

    import j2a.cli as cli

    seen = []

    def fake_run(args, check):
        seen.append(args)
        path = args[-1]
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if "바꿈" in text:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text.replace("바꿈", "고침"))

    monkeypatch.setenv("EDITOR", "myeditor --wait")
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert cli.edit_text("바꿈\n", ".yml") == "고침\n"
    assert cli.edit_text("그대로\n", ".yml") is None
    assert seen[0][:2] == ["myeditor", "--wait"]
    assert seen[0][-1].endswith(".yml")

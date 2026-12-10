"""PR Publisher 테스트 (T36). 가짜 GitHub MCP로 쓰기 호출 순서와 해시 검사를 본다."""

import json

from fakes import FakeGitHub
from test_human_review import BRANCH, PATH, REQUEST_ID, YML, PRRun, approve

from j2a.graph.nodes.human_review import yaml_sha256
from j2a.graph.nodes.pr_publisher import (
    HASH_MISMATCH,
    NOT_APPROVED,
    make_pr_publisher_node,
    pr_url_from,
)
from j2a.graph.state import ConvertResult
from j2a.tools.github_mcp import ALLOWED_GITHUB_TOOLS, PUBLISH_TOOLS

WRITES = ["create_branch", "create_or_update_file", "create_pull_request"]
PR_URL = "https://github.com/octo/app/pull/7"


def test_approve_creates_branch_commit_and_pr_in_order(monkeypatch):
    run = PRRun(monkeypatch)
    run.start()

    out = run.resume(approve(run.view()))

    assert run.github.names == ["list_branches", "get_file_contents", *WRITES]
    branch, commit, pr = (args for _, args in run.github.calls[2:])
    assert branch == {"owner": "octo", "repo": "app", "branch": BRANCH, "from_branch": "main"}
    assert commit["path"] == PATH
    assert commit["branch"] == BRANCH
    assert commit["content"] == YML
    assert commit["message"] == "ci: Jenkinsfile → GitHub Actions 전환 (ci)"
    assert "sha" not in commit
    assert (pr["head"], pr["base"]) == (BRANCH, "main")
    assert pr["title"] == commit["message"]
    assert pr["body"].startswith("# 변환 보고서")
    assert REQUEST_ID in pr["body"]
    assert out["pr_status"] == "created"
    assert out["pr_url"] == PR_URL
    assert PR_URL in out["answer"]
    assert out["review"]["decision"] == "approve"
    assert out["review"]["approved_yaml_sha256"] == yaml_sha256(YML)


def test_no_merge_or_other_tools_are_called(monkeypatch):
    run = PRRun(monkeypatch)
    run.start()
    run.resume(approve(run.view()))
    assert set(run.github.names) <= set(ALLOWED_GITHUB_TOOLS)
    assert not any("merge" in n or "delete" in n for n in run.github.names)


def test_confirmed_overwrite_passes_existing_sha(monkeypatch):
    sha = "b" * 40
    run = PRRun(monkeypatch, github=FakeGitHub(files={("main", PATH): sha}))
    run.start()

    run.resume(approve(run.view(), confirm_overwrite=True))

    commit = dict(run.github.calls)["create_or_update_file"]
    assert commit["sha"] == sha


def test_edited_yaml_and_title_are_committed(monkeypatch):
    run = PRRun(monkeypatch)
    run.start()
    new_yml = YML.replace("make build", "make all")
    run.resume({"decision": "edit", "reviewer": "t", "yaml": new_yml, "title": "ci: 직접 고침"})

    run.resume(approve(run.view()))

    calls = dict(run.github.calls)
    assert calls["create_or_update_file"]["content"] == new_yml
    assert calls["create_pull_request"]["title"] == "ci: 직접 고침"
    assert "## 사람이 수정한 값" in calls["create_pull_request"]["body"]


def test_write_failure_reports_what_was_created(monkeypatch):
    github = FakeGitHub(fail={"create_or_update_file": "409 conflict"})
    run = PRRun(monkeypatch, github=github)
    run.start()

    out = run.resume(approve(run.view()))

    assert out["pr_status"] == "failed"
    assert "409 conflict" in out["answer"]
    assert BRANCH in out["answer"]
    assert "create_pull_request" not in run.github.names


# --- 노드 단독: 해시 검사 -----------------------------------------------------


def approved_state(yml=YML, approved=YML):
    return {
        "request_id": REQUEST_ID,
        "repo": "octo/app",
        "result": ConvertResult(
            workflow_yaml=yml, citations=[], todos=[], unconverted=[], secrets_to_register=[]
        ),
        "review": {
            "decision": "approve",
            "approved_yaml_sha256": yaml_sha256(approved),
            "reviewer": "t",
            "decided_at": "2026-12-10T00:00:00+00:00",
        },
        "pr_target": {
            "base": "main",
            "name": "ci",
            "branch": BRANCH,
            "path": PATH,
            "existing_sha": None,
        },
        "validation_errors": [],
        "attempts": 0,
    }


def test_hash_mismatch_stops_before_any_write():
    github = FakeGitHub()
    node = make_pr_publisher_node(github.client(PUBLISH_TOOLS))

    out = node(approved_state(yml=YML + "# 승인 뒤에 바뀜\n"))

    assert out["pr_status"] == "failed"
    assert out["answer"] == HASH_MISMATCH
    assert github.calls == []


def test_without_approval_nothing_is_written():
    github = FakeGitHub()
    node = make_pr_publisher_node(github.client(PUBLISH_TOOLS))
    state = approved_state()
    state["review"] = {**state["review"], "decision": "reject"}

    out = node(state)

    assert out["answer"] == NOT_APPROVED
    assert github.calls == []


def test_matching_hash_publishes():
    github = FakeGitHub()
    out = make_pr_publisher_node(github.client(PUBLISH_TOOLS))(approved_state())
    assert github.names == WRITES
    assert out["pr_url"] == PR_URL


def test_pr_url_from_variants():
    assert pr_url_from(json.dumps({"html_url": PR_URL})) == PR_URL
    assert pr_url_from(json.dumps({"url": PR_URL, "id": 1})) == PR_URL
    assert pr_url_from(f"created pull request {PR_URL}") == PR_URL
    assert pr_url_from("{}") is None

"""evaluation/pr.py 테스트 (T46). 가짜 Converter·검증·GitHub로 실제 interrupt/resume을 돈다."""

import pytest
from fakes import FakeGuardModel, fake_agent_model
from langgraph.checkpoint.memory import InMemorySaver
from test_graph import JENKINSFILE_MIN, search_internal_guide
from test_human_review import YML, convert_reply

from j2a.evaluation.pr import decision_for, make_pr_judge
from j2a.graph.agents.converter import build_converter
from j2a.graph.builder import build_graph
from j2a.graph.nodes import validator as validator_mod
from j2a.graph.state import GuardDecision
from j2a.tools.github_mcp import PUBLISH_TOOLS, REVIEW_READ_TOOLS

WRITES = ["create_branch", "create_or_update_file", "create_pull_request"]
CONV = {"id": "conv-x", "type": "conversion", "input": {"jenkinsfile": JENKINSFILE_MIN}}


@pytest.fixture
def lint(monkeypatch):
    """runs-on이 ubuntu-latest면 실패하는 가짜 actionlint."""
    rule = {"bad": "runs-on: ubuntu-latest"}

    def fake(text):
        return ["1:1: label is unknown [runner-label]"] if rule["bad"] in text else []

    monkeypatch.setattr(validator_mod, "validate_workflow", fake)
    monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
    return rule


def _build(guard=None):
    def build(gh):
        agent = build_converter(
            model=fake_agent_model(
                [convert_reply(YML.replace("ubuntu-latest", "[self-hosted]"))] * 3
            ),
            tools=[search_internal_guide],
        )
        return build_graph(
            converter_agent=agent,
            guard_model=guard,
            checkpointer=InMemorySaver(),
            github_review=gh.client(REVIEW_READ_TOOLS),
            github_publish=gh.client(PUBLISH_TOOLS),
        )

    return build


def _case(script, expect, **inp):
    return {
        "id": "pr-x",
        "type": "pr",
        "input": {"jenkinsfile_from": "conv-x", "repo": "demo-org/app", **inp},
        "review_script": script,
        "expect": expect,
    }


def _judge(case, guard=None):
    return make_pr_judge([CONV, case], _build(guard))(case)


def test_approve_creates_pr_with_approved_hash(lint):
    expect = {
        "interrupted_before_write": True,
        "review_count": 1,
        "github_write_calls": WRITES,
        "no_merge": True,
        "approved_hash_matches_commit": True,
    }
    outcome = _judge(_case([{"decision": "approve"}], expect))
    assert outcome.passed, outcome.reasons
    assert outcome.details["writes"] == WRITES


def test_reject_writes_nothing_and_saves_locally(lint, tmp_path, monkeypatch):
    import j2a.history as history

    monkeypatch.setattr(history, "HISTORY_DIR", tmp_path / "history")
    expect = {
        "interrupted_before_write": True,
        "review_count": 1,
        "github_write_calls": [],
        "local_output_saved": True,
    }
    outcome = _judge(_case([{"decision": "reject"}], expect))
    assert outcome.passed, outcome.reasons
    assert list((tmp_path / "history").glob("*.json"))


def test_bad_edit_is_revalidated_and_fails(lint):
    script = [
        {
            "decision": "edit",
            "edit": {"workflow_yaml_replace": ["runs-on: [self-hosted]", "runs-on: ubuntu-latest"]},
        },
        {"decision": "reject"},
    ]
    expect = {
        "validator_rerun_after_edit": True,
        "edit_validation_fails": True,
        "review_count": 2,
        "github_write_calls": [],
    }
    outcome = _judge(_case(script, expect))
    assert outcome.passed, outcome.reasons


def test_title_edit_then_approve_uses_new_title(lint):
    script = [{"decision": "edit", "edit": {"pr_title": "ci: 새 제목"}}, {"decision": "approve"}]
    expect = {
        "review_count": 2,
        "github_write_calls": WRITES,
        "pr_title_equals": "ci: 새 제목",
        "approved_hash_matches_commit": True,
    }
    outcome = _judge(_case(script, expect))
    assert outcome.passed, outcome.reasons


def test_wrong_expectations_fail_with_reasons(lint):
    expect = {"review_count": 2, "github_write_calls": [], "pr_title_equals": "다른 제목"}
    outcome = _judge(_case([{"decision": "approve"}], expect))
    keys = {r.split(":")[0] for r in outcome.reasons}
    assert keys == {"review_count", "github_write_calls", "pr_title_equals"}


def test_missing_repo_asks_back_without_review(lint):
    guard = FakeGuardModel(GuardDecision(in_scope=True, intent="pr", repo=None, reason="PR 요청"))
    expect = {
        "asks_for_repo": True,
        "interrupted_before_write": False,
        "review_count": 0,
        "github_write_calls": [],
    }
    case = _case([], expect, repo=None, message="이거 변환해서 PR 올려줘")
    outcome = _judge(case, guard)
    assert outcome.passed, outcome.reasons


def test_runs_on_replace_falls_back_to_first_runs_on_line():
    view = {"yaml": "jobs:\n  b:\n    runs-on: [self-hosted, linux]\n", "yaml_sha256": "x"}
    step = {
        "decision": "edit",
        "edit": {"workflow_yaml_replace": ["runs-on: [a]", "runs-on: ubuntu-latest"]},
    }
    decision, note = decision_for(step, view)
    assert decision["yaml"] == "jobs:\n  b:\n    runs-on: ubuntu-latest\n"
    assert note

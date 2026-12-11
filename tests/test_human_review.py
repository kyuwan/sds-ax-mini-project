"""Human Review 노드 테스트 (T34). 가짜 Converter, 가짜 검증, 가짜 GitHub MCP를 쓴다.

그래프는 InMemorySaver로 실제 `interrupt()`에서 멈추고, 결정은 `Command(resume=...)`로 넣는다.
"""

import json

import pytest
from fakes import FakeGitHub, fake_agent_model
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from test_graph import JENKINSFILE_MIN, search_internal_guide

from j2a.graph.agents.converter import build_converter
from j2a.graph.builder import build_graph, initial_state, route_after_mask
from j2a.graph.checkpoint import thread_config
from j2a.graph.nodes import validator as validator_mod
from j2a.graph.nodes.human_review import yaml_sha256
from j2a.tools.github_mcp import PUBLISH_TOOLS, REVIEW_READ_TOOLS

REQUEST_ID = "3f9a1c2e-7b4d-4e1a-9c3b-0123456789ab"
BRANCH = "j2a/ci-3f9a1c2e"
PATH = ".github/workflows/ci.yml"
YML = (
    "on: push\njobs:\n  build:\n    runs-on: [self-hosted, linux, x64, standard]\n"
    "    steps:\n      - run: make build\n"
)
SECRET = "supersecret123"
READS = set(REVIEW_READ_TOOLS)


def convert_reply(yml: str = YML) -> AIMessage:
    data = {
        "workflow_yaml": yml,
        "citations": [{"yaml_path": "on", "value": "push", "source": "Jenkinsfile:1"}],
        "todos": [],
        "unconverted": [],
        "secrets_to_register": [],
    }
    return AIMessage(content=json.dumps(data, ensure_ascii=False))


class PRRun:
    """PR 경로 하나를 실행하고 이어 가는 도우미."""

    def __init__(self, monkeypatch, github=None, yml=YML, lint=None, publish=True):
        self.github = github or FakeGitHub()
        self.lint = lint if lint is not None else (lambda text: [])
        monkeypatch.setattr(validator_mod, "validate_workflow", lambda text: self.lint(text))
        monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
        agent = build_converter(
            model=fake_agent_model([convert_reply(yml)] * 3), tools=[search_internal_guide]
        )
        kwargs = {"github_publish": self.github.client(PUBLISH_TOOLS)} if publish else {}
        self.graph = build_graph(
            converter_agent=agent,
            checkpointer=InMemorySaver(),
            github_review=self.github.client(REVIEW_READ_TOOLS),
            **kwargs,
        )
        self.config = thread_config(REQUEST_ID)

    def start(self, name="ci", base="main", repo="octo/app"):
        state = initial_state(REQUEST_ID, "pr", jenkinsfile=JENKINSFILE_MIN)
        state.update(repo=repo, pr_base=base, pr_name=name)
        return self.graph.invoke(state, config=self.config)

    def resume(self, decision):
        return self.graph.invoke(Command(resume=decision), config=self.config)

    def view(self):
        snapshot = self.graph.get_state(self.config)
        return snapshot.tasks[0].interrupts[0].value if snapshot.next else None

    def state(self):
        return self.graph.get_state(self.config).values

    def waiting(self) -> bool:
        return self.graph.get_state(self.config).next == ("human_review",)


def approve(view, **extra):
    return {
        "decision": "approve",
        "reviewer": "tester",
        "yaml_sha256": view["yaml_sha256"],
        **extra,
    }


# --- review_prepare ----------------------------------------------------------


def test_pauses_at_human_review_after_read_tools_only(monkeypatch):
    run = PRRun(monkeypatch)
    out = run.start()

    assert "__interrupt__" in out
    assert run.waiting()
    assert set(run.github.names) <= READS
    assert run.github.names == ["list_branches", "get_file_contents"]
    branches_call = run.github.calls[0][1]
    assert branches_call["owner"] == "octo" and branches_call["repo"] == "app"
    assert run.github.calls[1][1] == {
        "owner": "octo",
        "repo": "app",
        "path": PATH,
        "ref": "refs/heads/main",
    }
    assert run.state()["pr_status"] == "waiting"


def test_review_view_contents(monkeypatch):
    run = PRRun(monkeypatch)
    run.start()
    view = run.view()

    assert view["request_id"] == REQUEST_ID
    assert (view["repo"], view["base"], view["branch"], view["path"]) == (
        "octo/app",
        "main",
        BRANCH,
        PATH,
    )
    assert view["overwrite"] is False
    assert view["yaml"] == YML
    assert view["yaml_sha256"] == yaml_sha256(YML)
    assert view["title"] == "ci: Jenkinsfile → GitHub Actions 전환 (ci)"
    assert "# 변환 보고서" in view["report"]
    assert view["body"].startswith("# 변환 보고서")
    assert REQUEST_ID in view["body"]
    assert view["edit_errors"] == [] and view["notice"] is None


def test_name_is_normalized_for_branch_and_path(monkeypatch):
    run = PRRun(monkeypatch)
    run.start(name="Build App")
    view = run.view()
    assert view["branch"] == "j2a/build-app-3f9a1c2e"
    assert view["path"] == ".github/workflows/build-app.yml"


def test_existing_branch_fails_without_review(monkeypatch):
    run = PRRun(monkeypatch, github=FakeGitHub(branches=["main", BRANCH]))
    out = run.start()

    assert "__interrupt__" not in out
    assert out["pr_status"] == "failed"
    assert BRANCH in out["answer"]
    assert run.github.names == ["list_branches"]


def test_missing_base_fails(monkeypatch):
    run = PRRun(monkeypatch)
    out = run.start(base="develop")
    assert out["pr_status"] == "failed"
    assert "develop" in out["answer"]


def test_branch_list_reads_all_pages(monkeypatch):
    many = ["main"] + [f"feature-{i}" for i in range(150)] + [BRANCH]
    run = PRRun(monkeypatch, github=FakeGitHub(branches=many))
    out = run.start()
    assert out["pr_status"] == "failed"
    assert run.github.names == ["list_branches", "list_branches"]
    assert [c[1]["page"] for c in run.github.calls] == [1, 2]


def test_existing_file_shows_overwrite_warning(monkeypatch):
    sha = "a" * 40
    run = PRRun(monkeypatch, github=FakeGitHub(files={("main", PATH): sha}))
    run.start()
    assert run.view()["overwrite"] is True
    assert run.state()["pr_target"]["existing_sha"] == sha


def test_github_error_fails_with_masked_message(monkeypatch):
    github = FakeGitHub(fail={"list_branches": f"Bad credentials token={SECRET}"})
    run = PRRun(monkeypatch, github=github)
    out = run.start()
    assert out["pr_status"] == "failed"
    assert "Bad credentials" in out["answer"]
    assert SECRET not in out["answer"]


def test_invalid_name_fails_before_github(monkeypatch):
    run = PRRun(monkeypatch)
    out = run.start(name="배포")
    assert out["pr_status"] == "failed"
    assert run.github.calls == []


def test_failed_conversion_never_reaches_review(monkeypatch):
    run = PRRun(monkeypatch, lint=lambda text: ["1:1: 오류 [syntax-check]"])
    out = run.start()
    assert out["validation_errors"]
    assert "__interrupt__" not in out
    assert run.github.calls == []


# --- 승인 화면 마스킹 ----------------------------------------------------------


def test_review_view_is_masked(monkeypatch):
    yml = YML + f"      - run: echo password={SECRET}\n"
    run = PRRun(monkeypatch, yml=yml)
    run.start()
    view = run.view()
    for key in ("yaml", "report", "body"):
        assert SECRET not in view[key]


# --- 결정 검사 ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("decision", "notice"),
    [
        ("yes", "approve, edit, reject"),
        ({"decision": "merge", "reviewer": "t"}, "approve, edit, reject"),
        ({"decision": "approve"}, "결정자 이름"),
        ({"decision": "approve", "reviewer": "t", "yaml_sha256": "0" * 64}, "다릅니다"),
        ({"decision": "edit", "reviewer": "t"}, "고친 내용이 없습니다"),
    ],
)
def test_rejected_input_returns_to_review_with_notice(monkeypatch, decision, notice):
    run = PRRun(monkeypatch)
    run.start()
    calls = len(run.github.calls)

    run.resume(decision)

    assert run.waiting()
    assert notice in run.view()["notice"]
    assert len(run.github.calls) == calls


def test_overwrite_requires_confirmation(monkeypatch):
    run = PRRun(monkeypatch, github=FakeGitHub(files={("main", PATH): "a" * 40}))
    run.start()
    calls = len(run.github.calls)

    run.resume(approve(run.view()))

    assert run.waiting()
    assert "덮어쓰기" in run.view()["notice"]
    assert len(run.github.calls) == calls


def test_guard_pr_intent_is_not_run_as_pr():
    """Guard가 판정한 pr은 미리 정한 pr이 아니므로 checkpointer 없는 경로에서 멈추지 않는다."""
    assert route_after_mask({"intent": "pr", "repo": "o/r", "jenkinsfile": "x"}) == "converter"
    assert route_after_mask({"intent": "pr", "repo": "o/r"}) == "notice"
    assert route_after_mask({"intent": "pr", "jenkinsfile": "x"}) == "notice"


def test_approve_log_records_approved_hash(monkeypatch):
    """승인 로그에 결정한 사람과 승인한 yml 해시를 남긴다 (SERVICE.md 4.3절)."""
    from j2a.graph.nodes import human_review as human_review_mod

    events = []
    monkeypatch.setattr(human_review_mod, "log_event", lambda event, **f: events.append((event, f)))
    run = PRRun(monkeypatch)
    run.start()
    view = run.view()
    run.resume(approve(view))

    decisions = [f for e, f in events if e == "review.decision"]
    assert decisions == [
        {"decision": "approve", "reviewer": "tester", "approved_yaml_sha256": view["yaml_sha256"]}
    ]

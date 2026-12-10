"""변환 결과로 PR 시작 테스트 (UI 변환 탭의 PR 만들기).

변환을 한 번 한 뒤 `run_pr_from_conversion`으로 PR 경로를 시작한다. 다시 변환하지 않고
Validator에서 다시 검증한 다음, 실제 `interrupt()`에서 멈추는지 본다. 결정은 `Command(resume=...)`로
넣는다. 가짜 Converter, 가짜 검증, 가짜 GitHub MCP를 쓴다.
"""

from fakes import FakeGitHub, fake_agent_model
from langgraph.checkpoint.memory import InMemorySaver
from test_graph import JENKINSFILE_MIN, search_internal_guide
from test_human_review import REQUEST_ID, YML, approve, convert_reply

from j2a.graph.agents.converter import build_converter
from j2a.graph.builder import (
    build_graph,
    resume_pr,
    review_view,
    run_conversion,
    run_pr_from_conversion,
)
from j2a.graph.nodes import validator as validator_mod
from j2a.tools.github_mcp import PUBLISH_TOOLS, REVIEW_READ_TOOLS

WRITES = ["create_branch", "create_or_update_file", "create_pull_request"]
OTHER_YML = YML.replace("make build", "make other")


class Setup:
    def __init__(self, monkeypatch, replies):
        self.lint_errors: list[list[str]] = []  # 차례로 꺼내 쓰는 actionlint 결과
        monkeypatch.setattr(validator_mod, "validate_workflow", self._lint)
        monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
        self.model = fake_agent_model(replies)
        agent = build_converter(model=self.model, tools=[search_internal_guide])
        self.github = FakeGitHub()
        self.convert_graph = build_graph(converter_agent=agent)
        self.pr_graph = build_graph(
            converter_agent=agent,
            checkpointer=InMemorySaver(),
            github_review=self.github.client(REVIEW_READ_TOOLS),
            github_publish=self.github.client(PUBLISH_TOOLS),
        )

    def _lint(self, text):
        return self.lint_errors.pop(0) if self.lint_errors else []

    def calls(self) -> int:
        return len(self.model.seen)


def test_starts_from_conversion_without_converting_again(monkeypatch):
    setup = Setup(monkeypatch, [convert_reply(YML), convert_reply(OTHER_YML)])
    converted = run_conversion(JENKINSFILE_MIN, graph=setup.convert_graph)
    assert not converted["validation_errors"]
    before = setup.calls()

    out = run_pr_from_conversion(
        converted, "octo/app", setup.pr_graph, name="ci", request_id=REQUEST_ID
    )

    view = review_view(out)
    assert view is not None  # 승인 화면에서 멈춤
    assert view["yaml"] == YML  # 사람이 본 yml 그대로
    assert setup.calls() == before  # Converter를 다시 부르지 않음
    assert not set(WRITES) & set(setup.github.names)  # 승인 전 쓰기 없음
    assert out["attempts"] == converted["attempts"]


def test_approve_commits_converted_yml(monkeypatch):
    setup = Setup(monkeypatch, [convert_reply(YML)])
    converted = run_conversion(JENKINSFILE_MIN, graph=setup.convert_graph)
    out = run_pr_from_conversion(converted, "octo/app", setup.pr_graph, request_id=REQUEST_ID)

    final = resume_pr(REQUEST_ID, approve(review_view(out)), setup.pr_graph)

    assert final["pr_status"] == "created"
    assert setup.github.names[-3:] == WRITES
    commit = next(args for name, args in setup.github.calls if name == "create_or_update_file")
    assert commit["content"] == YML


def test_failed_revalidation_retries_with_history(monkeypatch):
    setup = Setup(monkeypatch, [convert_reply(YML), convert_reply(OTHER_YML)])
    converted = run_conversion(JENKINSFILE_MIN, graph=setup.convert_graph)
    history = len(converted["converter_messages"])
    setup.lint_errors = [["1:1: 다시 검증에서 난 오류"]]  # PR 시작 때 한 번 실패

    out = run_pr_from_conversion(converted, "octo/app", setup.pr_graph, request_id=REQUEST_ID)

    view = review_view(out)
    assert view is not None and view["yaml"] == OTHER_YML  # 고친 결과로 승인 화면
    assert out["attempts"] == converted["attempts"] + 1
    # 이전 대화 이력을 고치지 않고 오류 메시지를 덧붙여 이어 감
    assert out["converter_messages"][:history] == converted["converter_messages"]
    assert not set(WRITES) & set(setup.github.names)


def test_failed_conversion_never_reaches_review(monkeypatch):
    setup = Setup(monkeypatch, [convert_reply(YML)] * 6)
    setup.lint_errors = [["1:1: 오류"]] * 6  # 변환 3회와 PR 시작 뒤 재시도 모두 실패
    converted = run_conversion(JENKINSFILE_MIN, graph=setup.convert_graph)
    assert converted["validation_errors"] and converted["attempts"] == 3

    out = run_pr_from_conversion(converted, "octo/app", setup.pr_graph, request_id=REQUEST_ID)

    assert review_view(out) is None
    assert out["pr_status"] != "waiting"
    assert setup.github.names == []

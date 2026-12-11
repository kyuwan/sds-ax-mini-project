"""QA 에이전트 테스트 (T26). 가짜 모델과 가짜 tool을 쓴다(네트워크 없음)."""

import json
from pathlib import Path

import pytest
from fakes import FakeGuardModel, fake_agent_model
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool

from j2a.graph.agents.qa import (
    DOCS_TOOL,
    GUIDE_FIRST_MESSAGE,
    GUIDE_TOOL,
    NO_ANSWER,
    NO_SOURCES,
    build_qa,
    check_sources,
    default_tools,
    format_answer,
    group_sources,
    make_qa_node,
    section_title,
)
from j2a.graph.builder import build_graph, run_request
from j2a.graph.state import CheckedSource, GuardDecision, QAOutput, QAResult, QASource

GUIDE = "data/guide/jenkins-to-actions.md"
SECTION = "11. 자격 증명 (withCredentials → secrets)"
_GUIDE_LINES = (Path(__file__).parent.parent / GUIDE).read_text(encoding="utf-8").splitlines()
_S11 = next(n for n, line in enumerate(_GUIDE_LINES, 1) if line.startswith("## 11."))
_S12 = next(n for n, line in enumerate(_GUIDE_LINES, 1) if line.startswith("## 12."))
LINE = _S11 + 17  # 11절 안의 한 줄
DOC_URL = "https://docs.github.com/en/actions/how-tos/use-secrets"
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5


def make_tools():
    calls = {GUIDE_TOOL: [], DOCS_TOOL: []}

    @tool
    def search_internal_guide(query: str) -> str:
        """가짜 가이드 검색."""
        calls[GUIDE_TOOL].append(query)
        return f"[1] {GUIDE}:{_S11}-{_S12 - 1} | {SECTION}\n경로: 가이드 > {SECTION}\n{LINE}: 본문"

    @tool
    def search_github_docs(query: str) -> str:
        """가짜 GitHub 문서 검색."""
        calls[DOCS_TOOL].append(query)
        return f"[1] Using secrets | {DOC_URL}\n본문"

    return [search_internal_guide, search_github_docs], calls


def call(name: str, query: str, id_: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": {"query": query}, "id": id_}])


def final(answer: str = "secrets.NEXUS_USERNAME을 씁니다.", sources=None) -> AIMessage:
    sources = sources if sources is not None else [{"kind": "guide", "ref": f"{GUIDE}:{LINE}"}]
    return AIMessage(content=json.dumps({"answer": answer, "sources": sources}, ensure_ascii=False))


def run_qa(responses, question="withCredentials는 어떻게 바꿔?"):
    model = fake_agent_model(responses)
    tools, calls = make_tools()
    node = make_qa_node(build_qa(model=model, tools=tools))
    return node({"user_input": question}), model, calls


def test_guide_answer_does_not_call_docs():
    update, model, calls = run_qa([call(GUIDE_TOOL, "withCredentials", "g1"), final()])

    assert calls[GUIDE_TOOL] == ["withCredentials"]
    assert calls[DOCS_TOOL] == []
    result = update["qa_result"]
    assert result.sources == [CheckedSource(kind="guide", ref=f"{GUIDE}:{LINE}", title=SECTION)]
    assert update["answer"].endswith(f"출처:\n- {GUIDE}:{LINE} ({SECTION})")


def test_docs_before_guide_is_rejected():
    update, model, calls = run_qa(
        [call(DOCS_TOOL, "secrets", "d1"), final(sources=[{"kind": "docs", "ref": DOC_URL}])]
    )

    assert calls[DOCS_TOOL] == []
    tool_msgs = [m for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert tool_msgs[-1].content == GUIDE_FIRST_MESSAGE
    # 검색하지 못한 URL은 출처에서 빠진다
    assert update["qa_result"].sources == []
    assert NO_SOURCES in update["answer"]


def test_docs_after_guide_is_allowed():
    sources = [{"kind": "guide", "ref": f"{GUIDE}:{LINE}"}, {"kind": "docs", "ref": DOC_URL}]
    update, _, calls = run_qa(
        [
            call(GUIDE_TOOL, "secret", "g1"),
            call(DOCS_TOOL, "encrypted secrets", "d1"),
            final(sources=sources),
        ]
    )

    assert calls[DOCS_TOOL] == ["encrypted secrets"]
    assert [s.ref for s in update["qa_result"].sources] == [f"{GUIDE}:{LINE}", DOC_URL]
    assert f"- {DOC_URL}" in update["answer"]


def test_question_and_answer_are_masked():
    update, model, _ = run_qa(
        [call(GUIDE_TOOL, "token", "g1"), final(answer=f"토큰 {FAKE_TOKEN}은 secret으로")],
        question=f"토큰 {FAKE_TOKEN} 어떻게 넣어?",
    )

    sent = "\n".join(str(m.content) for m in model.seen[0])
    assert FAKE_TOKEN not in sent
    assert FAKE_TOKEN not in update["answer"]


def test_missing_structured_output():
    class NoResult:
        def invoke(self, payload):
            return {"messages": payload["messages"]}

    update = make_qa_node(NoResult())({"user_input": "질문"})

    assert update == {"qa_result": None, "answer": NO_ANSWER}


def guide_msg(start=_S11, end=_S12 - 1) -> ToolMessage:
    return ToolMessage(
        content=f"[1] {GUIDE}:{start}-{end} | {SECTION}\n본문",
        tool_call_id="g1",
        name=GUIDE_TOOL,
    )


def docs_msg(url=DOC_URL) -> ToolMessage:
    return ToolMessage(content=f"[1] 제목 | {url}\n본문", tool_call_id="d1", name=DOCS_TOOL)


def output(*sources: tuple[str, str]) -> QAOutput:
    return QAOutput(answer="답", sources=[QASource(kind=k, ref=r) for k, r in sources])


@pytest.mark.parametrize(
    ("ref", "reason"),
    [
        (f"{GUIDE}:{_S12 + 30}", "범위 밖"),  # 검색 결과(11절) 밖
        (f"{GUIDE}:99999", "가이드에 없는 줄"),
        ("data/guide/없는파일.md:1", "가이드에 없는 줄"),
        ("Jenkinsfile:3", "가이드에 없는 줄"),
        (f"{GUIDE}", "형식"),
        (f"{GUIDE}:220-230", "형식"),
    ],
)
def test_bad_guide_source_is_dropped(ref, reason):
    result = check_sources(output(("guide", ref)), [guide_msg()])

    assert result.sources == []
    assert len(result.dropped) == 1 and reason in result.dropped[0]


def test_guide_source_without_search_is_dropped():
    result = check_sources(output(("guide", f"{GUIDE}:{LINE}")), [])

    assert result.sources == []


def test_error_tool_result_does_not_count():
    rejected = ToolMessage(
        content=f"[1] 제목 | {DOC_URL}", tool_call_id="d1", name=DOCS_TOOL, status="error"
    )

    result = check_sources(output(("docs", DOC_URL)), [rejected])

    assert result.sources == []


def test_docs_url_is_normalized_and_deduplicated():
    result = check_sources(
        output(("docs", DOC_URL + "/#section"), ("docs", DOC_URL + "/#section")),
        [docs_msg()],
    )

    assert [s.ref for s in result.sources] == [DOC_URL + "/#section"]


def test_unknown_url_is_dropped():
    result = check_sources(output(("docs", "https://docs.github.com/en/other")), [docs_msg()])

    assert result.sources == []
    assert "공식 문서 검색 결과에 없는 URL" in result.dropped[0]


def test_section_title_uses_h2():
    lines = ["# 가이드", "서문", "## 1. 첫 절", "### 하위", "본문"]

    assert section_title(lines, 5) == "1. 첫 절"
    assert section_title(lines, 2) == "가이드"


def test_format_answer_masks_and_lists_sources():
    result = QAResult(
        answer=f"값은 {FAKE_TOKEN}",
        sources=[
            CheckedSource(kind="guide", ref=f"{GUIDE}:{LINE}", title=SECTION),
            CheckedSource(kind="docs", ref=DOC_URL),
        ],
        dropped=[],
    )

    text = format_answer(result)

    assert FAKE_TOKEN not in text
    assert text.endswith(f"출처:\n- {GUIDE}:{LINE} ({SECTION})\n- {DOC_URL}")


def test_default_tools_have_no_github_mcp():
    assert {t.name for t in default_tools()} == {GUIDE_TOOL, DOCS_TOOL}


def test_qa_route_in_graph(monkeypatch):
    model = fake_agent_model([call(GUIDE_TOOL, "withCredentials", "g1"), final()])
    tools, _ = make_tools()
    guard = FakeGuardModel(GuardDecision(in_scope=True, intent="qa", repo=None, reason="질문"))
    graph = build_graph(
        converter_agent=object(),
        guard_model=guard,
        qa_node=make_qa_node(build_qa(model=model, tools=tools)),
    )

    final_state = run_request("withCredentials는 어떻게 바꿔?", graph=graph)

    assert final_state["intent"] == "qa"
    assert final_state["qa_result"].sources[0].title == SECTION
    assert f"{GUIDE}:{LINE}" in final_state["answer"]


def test_group_sources_merges_lines_of_same_section():
    sources = [
        CheckedSource(kind="guide", ref=f"{GUIDE}:226", title=SECTION),
        CheckedSource(kind="docs", ref=DOC_URL),
        CheckedSource(kind="guide", ref=f"{GUIDE}:{LINE}", title=SECTION),
        CheckedSource(kind="guide", ref=f"{GUIDE}:10", title="다른 절"),
    ]

    assert group_sources(sources) == [
        f"{GUIDE}:226, {LINE} ({SECTION})",
        DOC_URL,
        f"{GUIDE}:10 (다른 절)",
    ]

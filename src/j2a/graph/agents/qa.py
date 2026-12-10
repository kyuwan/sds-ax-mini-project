"""QA 서브 에이전트: 출처가 달린 답변 (SERVICE.md 3.3절, 4.4절).

- tool은 `search_internal_guide`(사내 가이드)와 `search_github_docs`(GitHub 공식 문서) 둘뿐이다.
  GitHub MCP tool은 넘기지 않는다.
- 가이드를 먼저 검색해야 공식 문서를 검색할 수 있다. 순서는 `GuideFirstMiddleware`가 코드로 지킨다.
- 구조화 출력은 `ProviderStrategy(QAOutput)`로 받는다.
- 출처는 코드로 검사한다(`check_sources`). 이번 대화의 tool 결과에 실제로 나온 것만 남긴다.
  - 가이드: `파일:줄`이 가이드 검색 결과 범위 안이고 실제 파일에 있는 줄인지 확인하고,
    섹션 제목(그 줄이 속한 H2)을 코드가 붙인다.
  - 공식 문서: `search_github_docs`가 돌려준 URL만 인정한다.
"""

import re
from pathlib import Path

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool

from j2a.citation import GUIDE_DIR
from j2a.graph.state import CheckedSource, J2AState, QAOutput, QAResult
from j2a.llm import get_chat_model
from j2a.logging_setup import log_event
from j2a.masking import mask
from j2a.middleware import default_middleware
from j2a.prompts import load_prompt
from j2a.tools.docs_search import make_docs_search_tool
from j2a.tools.guide_search import make_guide_search_tool

GUIDE_TOOL = "search_internal_guide"
DOCS_TOOL = "search_github_docs"
GUIDE_FIRST_MESSAGE = (
    f"먼저 `{GUIDE_TOOL}`로 사내 가이드를 검색하세요. "
    f"가이드에 없을 때만 `{DOCS_TOOL}`를 쓸 수 있습니다."
)
NO_ANSWER = "답변을 만들지 못했습니다. 질문을 바꿔 다시 물어 주세요."
NO_SOURCES = "출처: 없음 (근거를 확인할 수 있는 출처가 없습니다)"

# guide_search 결과 머리줄: `[n] 파일:시작-끝 | 제목`
_GUIDE_HEADER = re.compile(r"^\[\d+\] (\S+):(\d+)-(\d+) \|", re.MULTILINE)
# docs_search 결과 머리줄: `[n] 제목 | URL`
_DOCS_HEADER = re.compile(r"^\[\d+\] .* \| (https://\S+)$", re.MULTILINE)
_GUIDE_REF = re.compile(r"^(?P<file>\S+):(?P<line>\d+)$")
_H1 = re.compile(r"^# (?!#)(.+?)\s*$")
_H2 = re.compile(r"^## (?!#)(.+?)\s*$")


def default_tools() -> list[BaseTool]:
    """QA의 기본 tool. GitHub MCP tool은 넣지 않는다."""
    return [make_guide_search_tool(), make_docs_search_tool()]


def _tool_messages(messages: list[AnyMessage], name: str) -> list[ToolMessage]:
    return [
        m for m in messages if isinstance(m, ToolMessage) and m.name == name and m.status != "error"
    ]


class GuideFirstMiddleware(AgentMiddleware):
    """가이드를 검색하기 전에는 공식 문서 검색을 거부한다."""

    def wrap_tool_call(self, request, handler):
        call = request.tool_call
        if call["name"] == DOCS_TOOL:
            state = request.state if isinstance(request.state, dict) else {}
            if not _tool_messages(state.get("messages") or [], GUIDE_TOOL):
                log_event("qa.docs_before_guide")
                return ToolMessage(
                    content=GUIDE_FIRST_MESSAGE,
                    tool_call_id=call["id"],
                    name=call["name"],
                    status="error",
                )
        return handler(request)


def build_qa(model: BaseChatModel | None = None, tools: list[BaseTool] | None = None):
    """QA 에이전트를 만든다. 인자를 비우면 Bedrock 모델과 기본 tool을 쓴다."""
    return create_agent(
        model if model is not None else get_chat_model(),
        tools=tools if tools is not None else default_tools(),
        system_prompt=load_prompt("qa"),
        response_format=ProviderStrategy(QAOutput),
        middleware=[*default_middleware(), GuideFirstMiddleware()],
    )


def guide_ranges(messages: list[AnyMessage]) -> dict[str, list[tuple[int, int]]]:
    """이번 대화에서 가이드 검색이 돌려준 `파일 → [(시작, 끝)]`."""
    ranges: dict[str, list[tuple[int, int]]] = {}
    for m in _tool_messages(messages, GUIDE_TOOL):
        for file, start, end in _GUIDE_HEADER.findall(str(m.text)):
            ranges.setdefault(file, []).append((int(start), int(end)))
    return ranges


def _normalize_url(url: str) -> str:
    return url.split("#", 1)[0].rstrip("/")


def docs_urls(messages: list[AnyMessage]) -> set[str]:
    """이번 대화에서 공식 문서 검색이 돌려준 URL(조각·끝 `/` 제거)."""
    return {
        _normalize_url(url)
        for m in _tool_messages(messages, DOCS_TOOL)
        for url in _DOCS_HEADER.findall(str(m.text))
    }


def section_title(lines: list[str], line: int) -> str | None:
    """`line`(1부터)이 속한 H2 제목. H2 앞이면 H1 제목."""
    for text in reversed(lines[:line]):
        if match := _H2.match(text):
            return match[1]
    for text in lines[:line]:
        if match := _H1.match(text):
            return match[1]
    return None


def _guide_files(guide_dir: Path, root: Path) -> dict[str, list[str]]:
    return {
        path.resolve().relative_to(root.resolve()).as_posix(): path.read_text(
            encoding="utf-8"
        ).splitlines()
        for path in sorted(guide_dir.glob("*.md"))
    }


def check_sources(
    output: QAOutput,
    messages: list[AnyMessage],
    guide_dir: Path = GUIDE_DIR,
    root: Path = Path("."),
) -> QAResult:
    """출처를 검사해 통과한 것만 남긴다. 가이드 출처에는 섹션 제목을 붙인다."""
    ranges = guide_ranges(messages)
    urls = docs_urls(messages)
    files = _guide_files(guide_dir, root)
    kept: list[CheckedSource] = []
    dropped: list[str] = []
    seen: set[tuple[str, str]] = set()
    for source in output.sources:
        ref = source.ref.strip()
        if (source.kind, ref) in seen:
            continue
        seen.add((source.kind, ref))
        if source.kind == "docs":
            if _normalize_url(ref) in urls:
                kept.append(CheckedSource(kind="docs", ref=ref))
            else:
                dropped.append(f"{ref}: 공식 문서 검색 결과에 없는 URL")
            continue
        match = _GUIDE_REF.match(ref)
        if not match:
            dropped.append(f"{ref}: `파일:줄` 형식이 아님")
            continue
        file, line = match["file"], int(match["line"])
        if file not in files or not 1 <= line <= len(files[file]):
            dropped.append(f"{ref}: 가이드에 없는 줄")
            continue
        if not any(start <= line <= end for start, end in ranges.get(file, [])):
            dropped.append(f"{ref}: 가이드 검색 결과 범위 밖의 줄")
            continue
        kept.append(CheckedSource(kind="guide", ref=ref, title=section_title(files[file], line)))
    return QAResult(answer=output.answer, sources=kept, dropped=dropped)


def group_sources(sources: list[CheckedSource]) -> list[str]:
    """출처를 화면용 줄로 묶는다. 같은 파일·같은 섹션의 가이드 줄은 한 줄로 합친다.

    예: `data/guide/jenkins-to-actions.md:226, 239 (11. 자격 증명)`. 처음 나온 순서를 지킨다.
    CLI(`j2a ask`)와 UI 질문하기 탭이 같이 쓴다. 마스킹은 부르는 쪽에서 한다.
    """
    groups: dict[tuple, list[str]] = {}
    for s in sources:
        m = _GUIDE_REF.match(s.ref) if s.kind == "guide" else None
        if m:
            groups.setdefault(("guide", m["file"], s.title), []).append(m["line"])
        else:
            groups.setdefault(("docs", s.ref, s.title), [])
    lines = []
    for (kind, ref, title), numbers in groups.items():
        text = f"{ref}:{', '.join(numbers)}" if kind == "guide" else ref
        lines.append(f"{text} ({title})" if title else text)
    return lines


def format_answer(result: QAResult) -> str:
    """답변 본문과 출처 목록. 같은 섹션의 가이드 줄은 한 줄로 묶는다. 마스킹을 거친다."""
    if not result.sources:
        return mask(f"{result.answer.strip()}\n\n{NO_SOURCES}")
    lines = [f"- {line}" for line in group_sources(result.sources)]
    return mask(f"{result.answer.strip()}\n\n출처:\n" + "\n".join(lines))


def make_qa_node(agent=None):
    """그래프용 QA 노드를 만든다. agent를 비우면 처음 호출할 때 Bedrock QA 에이전트를 만든다."""
    holder: dict = {}
    if agent is not None:
        holder["agent"] = agent

    def qa_node(state: J2AState) -> dict:
        if "agent" not in holder:
            holder["agent"] = build_qa()
        out = holder["agent"].invoke({"messages": [HumanMessage(state.get("user_input") or "")]})
        output = out.get("structured_response")
        if not isinstance(output, QAOutput):
            log_event("qa.result", has_result=False)
            return {"qa_result": None, "answer": NO_ANSWER}
        messages = out.get("messages") or []
        result = check_sources(output, messages)
        log_event(
            "qa.result",
            has_result=True,
            sources=[s.ref for s in result.sources],
            dropped=result.dropped,
            guide_searches=len(_tool_messages(messages, GUIDE_TOOL)),
            docs_searches=len(_tool_messages(messages, DOCS_TOOL)),
        )
        return {"qa_result": result, "answer": format_answer(result)}

    return qa_node

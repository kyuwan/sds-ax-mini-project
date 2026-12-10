"""Converter 서브 에이전트: Jenkinsfile → `ConvertResult` (SERVICE.md 4.4절).

- tool은 `search_internal_guide`(가이드 검색)와 `list_allowed_actions`(Action 목록 조회) 둘뿐이다.
  GitHub tool은 넘기지 않는다. Action 목록은 프롬프트에 넣지 않고 tool로 조회한다.
- 구조화 출력은 `ProviderStrategy(ConvertResult)`로 명시한다 (CLAUDE.md 구조화 출력 항목).
- 마스킹·로깅 미들웨어(`j2a.middleware`)를 붙여 LLM·tool로 오가는 텍스트를 가리고 호출을 기록한다.
- Jenkinsfile은 마스킹한 뒤 줄 번호를 붙여 보낸다. 모델이 `Jenkinsfile:줄`로 인용하게 하기 위해서다.
"""

from langchain.agents import create_agent
from langchain.agents.structured_output import (
    ProviderStrategy,
    StructuredOutputValidationError,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool

from j2a.citation import JENKINSFILE_SOURCE
from j2a.graph.nodes.validator import build_feedback_message
from j2a.graph.state import ConvertResult, J2AState
from j2a.llm import get_chat_model
from j2a.logging_setup import log_event
from j2a.masking import mask
from j2a.middleware import default_middleware
from j2a.prompts import load_prompt
from j2a.tools.allowlist_lookup import make_allowlist_tool
from j2a.tools.guide_search import make_guide_search_tool


class ConverterError(RuntimeError):
    """Converter가 구조화 출력을 돌려주지 않았을 때 발생한다."""


def default_tools() -> list[BaseTool]:
    """Converter의 기본 tool. GitHub tool은 넣지 않는다."""
    return [make_guide_search_tool(), make_allowlist_tool()]


def build_converter(model: BaseChatModel | None = None, tools: list[BaseTool] | None = None):
    """Converter 에이전트를 만든다.

    인자를 비우면 Bedrock 모델과 기본 tool(가이드 검색, Action 목록 조회)을 쓴다.
    """
    return create_agent(
        model if model is not None else get_chat_model(),
        tools=tools if tools is not None else default_tools(),
        system_prompt=load_prompt("converter"),
        response_format=ProviderStrategy(ConvertResult),
        middleware=default_middleware(),
    )


def format_jenkinsfile(text: str) -> str:
    """마스킹한 텍스트(Jenkinsfile, SL 파일)의 각 줄 앞에 `N: ` 번호를 붙인다."""
    lines = mask(text).splitlines()
    return "\n".join(f"{n}: {line}" for n, line in enumerate(lines, 1))


NO_SHARED_LIB = "Shared Library 소스는 주어지지 않았다."


def build_request(jenkinsfile: str, shared_lib: dict[str, str] | None = None) -> str:
    """Converter에 보낼 첫 사용자 메시지를 만든다. SL 파일이 있으면 파일마다 덧붙인다."""
    parts = [
        f"다음 Jenkinsfile을 GitHub Actions 워크플로로 변환해라. "
        f"각 줄 앞의 번호는 줄 번호이고, 인용할 때는 `{JENKINSFILE_SOURCE}:<줄>`로 쓴다.\n\n"
        f"```\n{format_jenkinsfile(jenkinsfile)}\n```"
    ]
    if not shared_lib:
        parts.append(NO_SHARED_LIB)
    else:
        parts.append(
            "아래는 Jenkinsfile이 쓰는 Shared Library 소스다. "
            "이 파일의 줄은 `<파일 경로>:<줄>`로 인용한다(예: `vars/deployApp.groovy:3`)."
        )
        for name, body in shared_lib.items():
            parts.append(f"파일: {name}\n```\n{format_jenkinsfile(body)}\n```")
    return "\n\n".join(parts)


def run_converter(jenkinsfile: str, agent=None) -> ConvertResult:
    """Jenkinsfile 하나를 변환해 `ConvertResult`를 돌려준다."""
    agent = agent if agent is not None else build_converter()
    out = agent.invoke({"messages": [("user", build_request(jenkinsfile))]})
    result = out.get("structured_response")
    if not isinstance(result, ConvertResult):
        raise ConverterError("Converter가 ConvertResult를 돌려주지 않았습니다.")
    return result


def make_converter_node(agent):
    """그래프용 Converter 노드를 만든다.

    처음에는 Jenkinsfile 요청으로 시작하고, 재시도 때는 이전 대화 이력을 고치지 않고
    검증 오류를 새 사용자 메시지로 덧붙인다 (thinking 블록 제약, CLAUDE.md).
    구조화 출력이 없거나 JSON으로 읽을 수 없으면(예: 출력 토큰 한도에 걸려 응답이 잘림)
    `result`를 None으로 두고 Validator가 실패로 처리한다. 이때 대화 이력은 고치지 않는다.
    """

    def converter_node(state: J2AState) -> dict:
        history = list(state.get("converter_messages") or [])
        if history:
            messages = history + [
                HumanMessage(build_feedback_message(state.get("validation_errors") or []))
            ]
        else:
            request = build_request(state.get("jenkinsfile") or "", state.get("shared_lib"))
            messages = [HumanMessage(request)]
        try:
            out = agent.invoke({"messages": messages})
        except StructuredOutputValidationError as e:
            log_event(
                "converter.result",
                attempt=state.get("attempts", 0) + 1,
                has_result=False,
                error=type(e).__name__,
            )
            return {"result": None, "converter_messages": history}
        result = out.get("structured_response")
        ok = isinstance(result, ConvertResult)
        log_event(
            "converter.result",
            attempt=state.get("attempts", 0) + 1,
            has_result=ok,
            todos=len(result.todos) if ok else 0,
        )
        return {
            "result": result if ok else None,
            "converter_messages": out["messages"],
        }

    return converter_node

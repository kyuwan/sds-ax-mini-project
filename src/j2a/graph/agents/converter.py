"""Converter 서브 에이전트: Jenkinsfile → `ConvertResult` (SERVICE.md 4.4절).

- tool은 `search_internal_guide` 하나뿐이다. GitHub tool은 넘기지 않는다.
- 구조화 출력은 `ProviderStrategy(ConvertResult)`로 명시한다 (CLAUDE.md 구조화 출력 항목).
- Jenkinsfile은 마스킹한 뒤 줄 번호를 붙여 보낸다. 모델이 `Jenkinsfile:줄`로 인용하게 하기 위해서다.
"""

from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool

from j2a.graph.state import ConvertResult
from j2a.llm import get_chat_model
from j2a.masking import mask
from j2a.prompts import load_prompt
from j2a.tools.guide_search import make_guide_search_tool

JENKINSFILE_SOURCE = "Jenkinsfile"  # Jenkinsfile 인용에 쓰는 파일 이름 (`Jenkinsfile:줄`)


class ConverterError(RuntimeError):
    """Converter가 구조화 출력을 돌려주지 않았을 때 발생한다."""


def build_converter(model: BaseChatModel | None = None, tools: list[BaseTool] | None = None):
    """Converter 에이전트를 만든다. 인자를 비우면 Bedrock 모델과 기본 가이드 검색 tool을 쓴다."""
    return create_agent(
        model if model is not None else get_chat_model(),
        tools=tools if tools is not None else [make_guide_search_tool()],
        system_prompt=load_prompt("converter"),
        response_format=ProviderStrategy(ConvertResult),
    )


def format_jenkinsfile(text: str) -> str:
    """마스킹한 Jenkinsfile의 각 줄 앞에 `N: ` 번호를 붙인다."""
    lines = mask(text).splitlines()
    return "\n".join(f"{n}: {line}" for n, line in enumerate(lines, 1))


def build_request(jenkinsfile: str) -> str:
    """Converter에 보낼 첫 사용자 메시지를 만든다."""
    return (
        f"다음 Jenkinsfile을 GitHub Actions 워크플로로 변환해라. "
        f"각 줄 앞의 번호는 줄 번호이고, 인용할 때는 `{JENKINSFILE_SOURCE}:<줄>`로 쓴다.\n\n"
        f"```\n{format_jenkinsfile(jenkinsfile)}\n```"
    )


def run_converter(jenkinsfile: str, agent=None) -> ConvertResult:
    """Jenkinsfile 하나를 변환해 `ConvertResult`를 돌려준다."""
    agent = agent if agent is not None else build_converter()
    out = agent.invoke({"messages": [("user", build_request(jenkinsfile))]})
    result = out.get("structured_response")
    if not isinstance(result, ConvertResult):
        raise ConverterError("Converter가 ConvertResult를 돌려주지 않았습니다.")
    return result

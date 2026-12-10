"""Sonnet 5.5에서 동작하는 구조화 출력 방식을 실제 Bedrock 호출로 확인한다.

실행: uv run python scripts/check_structured_output.py
- `.env`의 Bedrock 설정을 쓰고, 비용을 줄이려고 effort는 low로 호출한다.
- 결과는 CLAUDE.md "구조화 출력" 항목에 기록한다. 모델을 바꾸면 다시 실행한다.
- 출력은 모두 마스킹을 거친다.
"""

from dataclasses import replace
from typing import Literal

from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from j2a.config import load_settings
from j2a.llm import get_chat_model
from j2a.masking import mask

QUESTION = "Jenkins 파이프라인을 GitHub Actions로 바꾸는 방법을 알려줘."


class GuardLike(BaseModel):
    """Guard 출력 형태의 작은 스키마."""

    in_scope: bool = Field(description="허용 주제(GitHub, Jenkins, 전환)인지")
    intent: Literal["convert", "pr", "qa", "refuse"]
    reason: str = Field(description="판정 이유 한 문장")


@tool
def search_internal_guide(query: str) -> str:
    """사내 전환 가이드에서 관련 내용을 찾는다."""
    return "가이드: Jenkins `sh 'make build'`는 Actions의 `run: make build` step으로 바꾼다."


def _report(name: str, fn) -> None:
    try:
        detail = fn()
        print(f"[성공] {name}: {mask(str(detail))[:200]}")
    except Exception as exc:  # 확인용 스크립트라 모든 오류를 한 줄로 보고한다
        print(f"[실패] {name}: {type(exc).__name__}: {mask(str(exc))[:300]}")


def main() -> None:
    model = get_chat_model(replace(load_settings(), bedrock_reasoning_effort="low"))

    for method in ("json_schema", "function_calling", "prompt_prefill"):

        def call(method=method):
            result = model.with_structured_output(GuardLike, method=method).invoke(QUESTION)
            assert isinstance(result, GuardLike), f"스키마 객체가 아님: {type(result).__name__}"
            return result

        _report(f"with_structured_output(method={method!r})", call)

    for label, response_format in (
        ("create_agent(response_format=스키마)", GuardLike),
        ("create_agent(response_format=ProviderStrategy)", ProviderStrategy(GuardLike)),
    ):

        def run_agent(response_format=response_format):
            agent = create_agent(
                model, tools=[search_internal_guide], response_format=response_format
            )
            out = agent.invoke(
                {"messages": [("user", QUESTION + " 먼저 사내 가이드를 검색해서 답해.")]}
            )
            result = out.get("structured_response")
            assert isinstance(result, GuardLike), f"스키마 객체가 아님: {type(result).__name__}"
            tool_called = any(getattr(m, "type", "") == "tool" for m in out["messages"])
            return f"tool 호출={tool_called}, {result}"

        _report(label, run_agent)


if __name__ == "__main__":
    main()

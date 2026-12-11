"""서브 에이전트용 마스킹·로깅 미들웨어 (SERVICE.md 4.3절).

- `MaskingMiddleware`: 모델에 보내는 Human·Tool 메시지, tool 인자(검색 쿼리 포함)와 결과,
  LLM 응답(텍스트, tool 호출 인자, 구조화 출력)을 `masking.mask`로 가린다.
  - AI 메시지의 thinking(reasoning) 블록은 서명이 있어 고치면 400 오류가 나므로 두고 간다.
  - 이전 턴 AI 메시지도 보낼 때 다시 고치지 않는다. 나올 때 이미 마스킹했기 때문이다.
- `LoggingMiddleware`: LLM 호출(`llm.call`)과 tool 호출(`tool.call`)을 `log_event`로 기록한다.

동기 호출(`invoke`)만 지원한다. 그래프가 동기로 돈다.
"""

import logging
import re
import time
from collections.abc import Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from pydantic import BaseModel

from j2a.logging_setup import log_event
from j2a.masking import mask

# 서명이 붙어 있어 고치면 안 되는 블록 타입
REASONING_BLOCK_TYPES = frozenset(
    {"reasoning", "reasoning_content", "thinking", "redacted_thinking"}
)
RESULT_PREVIEW_CHARS = 200
# guide_search 결과의 `[n] 파일:시작-끝` 머리줄
_SOURCE_LINE = re.compile(r"^\[\d+\] (\S+:\d+(?:-\d+)?)", re.MULTILINE)


def mask_data(obj: Any) -> Any:
    """dict·list·tuple·str을 재귀로 순회하며 문자열을 마스킹한다."""
    if isinstance(obj, str):
        return mask(obj)
    if isinstance(obj, dict):
        return {k: mask_data(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(mask_data(v) for v in obj)
    return obj


def _mask_content(content: Any) -> Any:
    if isinstance(content, str):
        return mask(content)
    if isinstance(content, list):
        return [
            block
            if isinstance(block, dict) and block.get("type") in REASONING_BLOCK_TYPES
            else mask_data(block)
            for block in content
        ]
    return content


def mask_message(msg: AnyMessage) -> AnyMessage:
    """메시지 내용을 마스킹한 사본을 돌려준다. 바뀐 것이 없으면 원래 객체를 그대로 돌려준다."""
    update: dict[str, Any] = {}
    content = _mask_content(msg.content)
    if content != msg.content:
        update["content"] = content
    if isinstance(msg, AIMessage) and msg.tool_calls:
        calls = [{**tc, "args": mask_data(tc["args"])} for tc in msg.tool_calls]
        if calls != msg.tool_calls:
            update["tool_calls"] = calls
    return msg.model_copy(update=update) if update else msg


def mask_structured(value: Any) -> Any:
    """구조화 출력(Pydantic 모델)의 문자열 필드를 마스킹한다."""
    if isinstance(value, BaseModel):
        return type(value).model_validate(mask_data(value.model_dump()))
    return mask_data(value)


def _as_response(out: Any) -> ModelResponse:
    return out if isinstance(out, ModelResponse) else ModelResponse(result=[out])


class MaskingMiddleware(AgentMiddleware):
    """LLM과 tool로 오가는 텍스트를 마스킹한다."""

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        messages = [
            mask_message(m) if isinstance(m, (HumanMessage, ToolMessage)) else m
            for m in request.messages
        ]
        response = _as_response(handler(request.override(messages=messages)))
        return ModelResponse(
            result=[mask_message(m) for m in response.result],
            structured_response=(
                mask_structured(response.structured_response)
                if response.structured_response is not None
                else None
            ),
        )

    def wrap_tool_call(self, request, handler):
        call = request.tool_call
        masked = request.override(tool_call={**call, "args": mask_data(call["args"])})
        result = handler(masked)
        return mask_message(result) if isinstance(result, ToolMessage) else result


def model_name(model: Any) -> str:
    """로그에 남길 모델 이름 (모델 ID가 있으면 그 값)."""
    for attr in ("model_id", "model_name", "model"):
        name = getattr(model, attr, None)
        if isinstance(name, str) and name:
            return name
    return type(model).__name__


def _elapsed_ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


class LoggingMiddleware(AgentMiddleware):
    """LLM 호출과 tool 호출을 구조화 로그로 남긴다."""

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        base = {"model": model_name(request.model), "messages": len(request.messages)}
        start = time.perf_counter()
        try:
            response = _as_response(handler(request))
        except Exception as e:
            log_event(
                "llm.call",
                level=logging.ERROR,
                **base,
                latency_ms=_elapsed_ms(start),
                status="error",
                error=type(e).__name__,
            )
            raise
        ai = next((m for m in response.result if isinstance(m, AIMessage)), None)
        usage = (ai.usage_metadata if ai is not None else None) or {}
        log_event(
            "llm.call",
            **base,
            latency_ms=_elapsed_ms(start),
            status="ok",
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            total_tokens=usage.get("total_tokens"),
            tool_calls=len(ai.tool_calls) if ai is not None else 0,
        )
        return response

    def wrap_tool_call(self, request, handler):
        call = request.tool_call
        base = {"tool": call["name"], "args": call["args"]}
        start = time.perf_counter()
        try:
            result = handler(request)
        except Exception as e:
            log_event(
                "tool.call",
                level=logging.ERROR,
                **base,
                latency_ms=_elapsed_ms(start),
                success=False,
                error=type(e).__name__,
            )
            raise
        fields: dict[str, Any] = {}
        success = True
        if isinstance(result, ToolMessage):
            text = str(result.text)
            success = result.status != "error"
            fields = {
                "result_chars": len(text),
                "result_preview": text[:RESULT_PREVIEW_CHARS],
                "sources": _SOURCE_LINE.findall(text),
            }
        log_event(
            "tool.call",
            level=logging.INFO if success else logging.WARNING,
            **base,
            latency_ms=_elapsed_ms(start),
            success=success,
            **fields,
        )
        return result


def default_middleware() -> list[AgentMiddleware]:
    """서브 에이전트(Converter, QA)용 미들웨어. 마스킹이 바깥이라 로그는 마스킹된 내용을 본다."""
    return [MaskingMiddleware(), LoggingMiddleware()]

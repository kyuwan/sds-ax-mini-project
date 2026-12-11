"""Bedrock 모델 팩토리 (ChatBedrockConverse, BedrockEmbeddings).

모든 LLM·임베딩 호출은 이 함수로 만든 모델을 쓴다. 모델 ID, 리전, effort는 `.env`에서 읽는다.
effort를 지원하지 않는 모델(Sonnet 4.5)이면 langchain-aws가 effort를 빼고 호출한다
(SERVICE.md 4.1절).
"""

import logging
import time
from collections.abc import Sequence
from typing import Any

from botocore.config import Config
from langchain_aws import BedrockEmbeddings, ChatBedrockConverse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage

from j2a.config import Settings, load_settings
from j2a.logging_setup import log_event
from j2a.middleware import model_name

# 구조화 출력 방식. scripts/check_structured_output.py로 확인한 방식이며 CLAUDE.md에 기록한다.
# Guard와 Converter는 이 상수만 쓴다.
STRUCTURED_OUTPUT_METHOD = "json_schema"

# Bedrock 응답 읽기 타임아웃(초). boto 기본값 60초는 긴 변환 응답(thinking + 구조화 출력)을
# 받기 전에 끊긴다. 타임아웃이면 boto가 같은 요청을 다시 보내므로 재시도는 1회만 둔다.
READ_TIMEOUT_SECONDS = 300
BOTO_CONFIG = Config(read_timeout=READ_TIMEOUT_SECONDS, retries={"max_attempts": 2})

# 임베딩 차원. 바꾸면 전부 다시 색인해야 한다 (SERVICE.md 5.2절).
EMBEDDING_DIMENSIONS = 1024


def get_chat_model(settings: Settings | None = None) -> ChatBedrockConverse:
    """설정대로 만든 ChatBedrockConverse. bedrock 필수 키가 없으면 ConfigError."""
    settings = settings or load_settings()
    settings.require("bedrock")
    return ChatBedrockConverse(
        model=settings.bedrock_model_id,
        region_name=settings.aws_default_region,
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
        aws_session_token=settings.aws_session_token,
        reasoning_effort=settings.bedrock_reasoning_effort,
        # 지정하지 않으면 Bedrock 기본값(4096)이 적용돼, 긴 Jenkinsfile에서 thinking이
        # 한도를 다 쓰고 구조화 출력이 비는 일이 생긴다.
        max_tokens=settings.bedrock_max_tokens,
        config=BOTO_CONFIG,
    )


def get_embeddings(settings: Settings | None = None) -> BedrockEmbeddings:
    """설정대로 만든 Titan 임베딩(1024차원, 정규화). bedrock 필수 키가 없으면 ConfigError."""
    settings = settings or load_settings()
    settings.require("bedrock")
    return BedrockEmbeddings(
        model_id=settings.bedrock_embedding_model_id,
        region_name=settings.aws_default_region,
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
        aws_session_token=settings.aws_session_token,
        dimensions=EMBEDDING_DIMENSIONS,
        normalize=True,
    )


def invoke_structured(
    model: BaseChatModel, schema: type, messages: Sequence[BaseMessage], purpose: str
) -> Any:
    """구조화 출력 단일 호출 (Guard, Jenkinsfile 생성). 파싱한 결과를 돌려준다.

    에이전트가 아닌 호출은 LoggingMiddleware를 거치지 않으므로, 여기서 `llm.call`(모델, 토큰 수,
    지연)을 남긴다 (SERVICE.md 4.3절). 토큰 수는 원본 응답의 `usage_metadata`에서 읽는다.
    """
    runnable = model.with_structured_output(
        schema, method=STRUCTURED_OUTPUT_METHOD, include_raw=True
    )
    base = {"purpose": purpose, "model": model_name(model), "messages": len(messages)}
    started = time.perf_counter()
    try:
        out = runnable.invoke(list(messages))
    except Exception as exc:
        log_event(
            "llm.call",
            level=logging.ERROR,
            **base,
            latency_ms=round((time.perf_counter() - started) * 1000),
            status="error",
            error=type(exc).__name__,
        )
        raise
    raw, parsed = (out.get("raw"), out.get("parsed")) if _is_raw_output(out) else (None, out)
    usage = getattr(raw, "usage_metadata", None) or {}
    log_event(
        "llm.call",
        **base,
        latency_ms=round((time.perf_counter() - started) * 1000),
        status="ok",
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        total_tokens=usage.get("total_tokens"),
    )
    return parsed


def _is_raw_output(out: Any) -> bool:
    """`include_raw=True` 결과({raw, parsed, parsing_error})인지."""
    return isinstance(out, dict) and "raw" in out and "parsed" in out

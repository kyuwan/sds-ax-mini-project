"""ChatBedrockConverse 팩토리.

모든 LLM 호출은 이 함수로 만든 모델을 쓴다. 모델 ID, 리전, effort는 `.env`에서 읽는다.
Sonnet 5.5는 adaptive thinking이 항상 켜져 있어 temperature를 넘기지 않는다(SERVICE.md 4.1절).
"""

from langchain_aws import ChatBedrockConverse

from j2a.config import Settings, load_settings

# 구조화 출력 방식. scripts/check_structured_output.py로 확인한 방식이며 CLAUDE.md에 기록한다.
# Guard와 Converter는 이 상수만 쓴다.
STRUCTURED_OUTPUT_METHOD = "json_schema"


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
    )

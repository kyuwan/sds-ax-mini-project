"""`.env` 설정 로드와 필수 키 검사.

명령마다 쓰는 키 묶음만 `Settings.require()`로 검사합니다.
비밀값은 오류 메시지나 로그에 넣지 않습니다.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

# 묶음 이름 → 필수 키
REQUIRED_GROUPS: dict[str, tuple[str, ...]] = {
    "bedrock": (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_DEFAULT_REGION",
        "BEDROCK_MODEL_ID",
        "BEDROCK_EMBEDDING_MODEL_ID",
    ),
    "actionlint": ("ACTIONLINT_PATH",),
    "github": ("GITHUB_PERSONAL_ACCESS_TOKEN", "GITHUB_TOOLS", "GITHUB_MCP_SERVER_PATH"),
}

# 마스킹 대상이 되는 비밀값 키
SECRET_KEYS: tuple[str, ...] = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "GITHUB_PERSONAL_ACCESS_TOKEN",
)

# Sonnet 5.5는 temperature 대신 thinking effort를 고정한다 (SERVICE.md 4.1절).
REASONING_EFFORTS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")

DEFAULTS: dict[str, str] = {
    "BEDROCK_REASONING_EFFORT": "medium",
    "BEDROCK_MAX_TOKENS": "32000",
    "CHROMA_PERSIST_DIR": "chroma",
    "CHECKPOINT_DB": "checkpoints/j2a.sqlite",
    "LOG_LEVEL": "INFO",
}


class ConfigError(Exception):
    """필수 설정 키가 없을 때 발생합니다."""


@dataclass(frozen=True)
class Settings:
    aws_access_key_id: str | None
    aws_secret_access_key: str | None
    aws_session_token: str | None
    aws_default_region: str | None
    bedrock_model_id: str | None
    bedrock_embedding_model_id: str | None
    bedrock_reasoning_effort: str
    bedrock_max_tokens: int
    github_personal_access_token: str | None
    github_tools: tuple[str, ...]
    github_host: str | None
    github_mcp_server_path: str | None
    actionlint_path: str | None
    chroma_persist_dir: str
    checkpoint_db: str
    log_level: str

    def _get(self, key: str) -> str | tuple[str, ...] | None:
        return getattr(self, key.lower())

    def require(self, *groups: str) -> None:
        """주어진 묶음의 필수 키가 모두 있는지 확인합니다. 빠진 키를 모두 모아 실패합니다."""
        unknown = [g for g in groups if g not in REQUIRED_GROUPS]
        if unknown:
            raise ValueError(f"알 수 없는 설정 묶음: {', '.join(unknown)}")
        missing: list[str] = []
        for group in groups:
            for key in REQUIRED_GROUPS[group]:
                if not self._get(key) and key not in missing:
                    missing.append(key)
        if missing:
            raise ConfigError(
                f"필수 설정이 없습니다: {', '.join(missing)}. "
                ".env.example을 참고해 .env에 값을 채우세요."
            )

    def secret_values(self) -> list[str]:
        """채워진 비밀값 목록. 마스킹 모듈이 실제 값 치환에 씁니다."""
        values = [self._get(key) for key in SECRET_KEYS]
        return [v for v in values if isinstance(v, str) and v]


def load_settings(
    env_file: str | Path = ".env", environ: Mapping[str, str] | None = None
) -> Settings:
    """`.env`와 환경 변수에서 설정을 읽습니다. 같은 키는 환경 변수가 우선합니다.

    `os.environ`은 고치지 않습니다.
    """
    file_values = dotenv_values(env_file) if Path(env_file).is_file() else {}
    env = os.environ if environ is None else environ

    def value(key: str) -> str | None:
        raw = env.get(key)
        if raw is None or raw.strip() == "":
            raw = file_values.get(key)
        if raw is None or raw.strip() == "":
            return DEFAULTS.get(key)
        return raw.strip()

    effort = (value("BEDROCK_REASONING_EFFORT") or DEFAULTS["BEDROCK_REASONING_EFFORT"]).lower()
    if effort not in REASONING_EFFORTS:
        raise ConfigError(
            f"BEDROCK_REASONING_EFFORT 값이 잘못되었습니다: {effort}. "
            f"허용 값: {', '.join(REASONING_EFFORTS)}"
        )

    raw_max = value("BEDROCK_MAX_TOKENS") or DEFAULTS["BEDROCK_MAX_TOKENS"]
    try:
        max_tokens = int(raw_max)
    except ValueError:
        max_tokens = 0
    if max_tokens <= 0:
        raise ConfigError(f"BEDROCK_MAX_TOKENS 값은 양의 정수여야 합니다: {raw_max}")

    tools = value("GITHUB_TOOLS")
    return Settings(
        aws_access_key_id=value("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=value("AWS_SECRET_ACCESS_KEY"),
        aws_session_token=value("AWS_SESSION_TOKEN"),
        aws_default_region=value("AWS_DEFAULT_REGION"),
        bedrock_model_id=value("BEDROCK_MODEL_ID"),
        bedrock_embedding_model_id=value("BEDROCK_EMBEDDING_MODEL_ID"),
        bedrock_reasoning_effort=effort,
        bedrock_max_tokens=max_tokens,
        github_personal_access_token=value("GITHUB_PERSONAL_ACCESS_TOKEN"),
        github_tools=tuple(t.strip() for t in tools.split(",") if t.strip()) if tools else (),
        github_host=value("GITHUB_HOST"),
        github_mcp_server_path=value("GITHUB_MCP_SERVER_PATH"),
        actionlint_path=value("ACTIONLINT_PATH"),
        chroma_persist_dir=value("CHROMA_PERSIST_DIR") or DEFAULTS["CHROMA_PERSIST_DIR"],
        checkpoint_db=value("CHECKPOINT_DB") or DEFAULTS["CHECKPOINT_DB"],
        log_level=value("LOG_LEVEL") or DEFAULTS["LOG_LEVEL"],
    )

"""JSON 한 줄 구조화 로그와 마스킹 필터 (SERVICE.md 4.3절).

- `j2a` 로거에만 핸들러를 붙인다. root는 건드리지 않으므로 외부 라이브러리 로그는 기록하지 않는다.
- 마스킹 필터는 핸들러에 붙는다. 그래서 자식 로거(`j2a.*`)에서 올라온 레코드에도 적용된다.
- 요청 ID는 `bind_request_id`로 묶은 구간 안의 모든 이벤트에 붙는다.
- 이벤트 이름 규칙: `request.start`, `validation.result`처럼 `대상.동작`.
  LLM·tool 호출은 `llm.call`, `tool.call`로 기록한다(LoggingMiddleware, T13).
"""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from j2a.config import Settings, load_settings
from j2a.masking import mask

LOGGER_NAME = "j2a"
EVENT_LOGGER_NAME = "j2a.event"
LOG_DIR = Path("logs")
LOG_FILE = "j2a.jsonl"

request_id_var: ContextVar[str | None] = ContextVar("j2a_request_id", default=None)


def _mask_value(value: Any) -> Any:
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {k: _mask_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_mask_value(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return mask(str(value))


class MaskingFilter(logging.Filter):
    """레코드의 메시지, 필드, 예외 문자열을 마스킹한다. 레코드를 기록하지 않고 버리지는 않는다."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_j2a_masked", False):
            return True
        record.msg = mask(record.getMessage())
        record.args = ()
        record.fields = _mask_value(getattr(record, "fields", None) or {})
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = mask(record.exc_text)
        record.exc_info = None  # 마스킹한 exc_text만 쓰게 한다
        record.request_id = request_id_var.get()
        record._j2a_masked = True
        return True


class JsonFormatter(logging.Formatter):
    """레코드를 JSON 한 줄로 만든다."""

    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        for key, value in (getattr(record, "fields", None) or {}).items():
            # 기본 칸은 덮지 않는다. 비어 있는 칸(묶지 않은 request_id)만 필드 값으로 채운다
            if data.get(key) is None:
                data[key] = value
        if record.exc_text:
            data["exc"] = record.exc_text
        return json.dumps(data, ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
    """스크립트용 사람이 읽는 형식. `이벤트 key=value ...`"""

    def format(self, record: logging.LogRecord) -> str:
        parts = [record.getMessage()]
        for key, value in (getattr(record, "fields", None) or {}).items():
            parts.append(f"{key}={value}")
        text = " ".join(parts)
        if record.exc_text:
            text += "\n" + record.exc_text
        return text


def setup_logging(
    settings: Settings | None = None, log_dir: Path | None = None, console: bool = False
) -> logging.Logger:
    """`j2a` 로거를 설정한다. 여러 번 불러도 핸들러를 중복으로 붙이지 않는다(교체).

    log_dir를 비우면 모듈 상수 `LOG_DIR`(테스트에서 바꿀 수 있음)을 쓴다.
    """
    settings = settings if settings is not None else load_settings()
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(settings.log_level.upper())
    logger.propagate = False

    log_dir = Path(log_dir if log_dir is not None else LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_dir / LOG_FILE, encoding="utf-8")
    file_handler.addFilter(MaskingFilter())
    file_handler.setFormatter(JsonFormatter())
    logger.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.addFilter(MaskingFilter())
        console_handler.setFormatter(ConsoleFormatter())
        logger.addHandler(console_handler)
    return logger


@contextmanager
def bind_request_id(request_id: str) -> Iterator[None]:
    """구간 안의 모든 로그 이벤트에 요청 ID를 붙인다."""
    token = request_id_var.set(request_id)
    try:
        yield
    finally:
        request_id_var.reset(token)


def log_event(event: str, level: int = logging.INFO, **fields: Any) -> None:
    """구조화 이벤트 하나를 기록한다. 필드 값은 필터에서 마스킹된다."""
    logging.getLogger(EVENT_LOGGER_NAME).log(level, event, extra={"fields": fields})

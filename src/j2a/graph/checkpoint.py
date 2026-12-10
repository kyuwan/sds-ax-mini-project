"""승인 대기 상태 저장소: SqliteSaver (SERVICE.md 3.2·4.1절).

- `request_id`를 그대로 checkpointer `thread_id`로 쓴다.
  `j2a resume`과 UI 승인 대기 탭이 이 ID로 이어 간다.
- 연결은 `check_same_thread=False`로 연다. Streamlit은 실행마다 다른 스레드에서 그래프를
  부른다. SqliteSaver가 내부 잠금으로 쓰기를 직렬화한다.
- 역직렬화는 허용 목록으로 제한한다. langgraph 기본값은 DB에 적힌 타입이면 무엇이든 다시
  만들기 때문에 상태 모델(`graph/state.py`)만 명시한다. langchain 메시지 등 기본 안전 타입은
  langgraph가 따로 허용한다.
- 변환(convert)과 질문(qa)은 저장하지 않는다. checkpointer는 PR 경로(`j2a pr`, UI 변환 탭의
  PR 만들기)에서만 붙인다.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver

from j2a.config import load_settings
from j2a.graph.state import (
    CheckedSource,
    Citation,
    ConvertResult,
    GuardDecision,
    QAOutput,
    QAResult,
    QASource,
    UnconvertedItem,
)

# checkpoint에서 다시 만들어도 되는 상태 모델
STATE_TYPES: tuple[type, ...] = (
    Citation,
    UnconvertedItem,
    ConvertResult,
    GuardDecision,
    QASource,
    QAOutput,
    CheckedSource,
    QAResult,
)


def make_serializer() -> JsonPlusSerializer:
    """상태 모델만 역직렬화를 허용하는 직렬화기."""
    allowed = [(cls.__module__, cls.__name__) for cls in STATE_TYPES]
    return JsonPlusSerializer(allowed_msgpack_modules=allowed)


def thread_config(request_id: str) -> dict[str, Any]:
    """그래프 실행 설정. `request_id` = `thread_id`."""
    return {"configurable": {"thread_id": request_id}}


@contextmanager
def open_checkpointer(path: str | Path | None = None) -> Iterator[SqliteSaver]:
    """`CHECKPOINT_DB`(기본 `checkpoints/j2a.sqlite`)에 연결한 SqliteSaver.

    나갈 때 연결을 닫는다.
    """
    db = Path(path if path is not None else load_settings().checkpoint_db)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db), check_same_thread=False)
    try:
        yield SqliteSaver(conn, serde=make_serializer())
    finally:
        conn.close()

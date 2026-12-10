"""Validator 코드 노드: Converter 결과를 actionlint로 검증한다 (SERVICE.md 4.4절).

- 통과하면 `validation_errors`를 비운다.
- 실패하면 오류를 담고 `attempts`를 1 늘린다. 3회 초과 판정과 Converter로 되돌리는 라우팅은
  그래프 조립(T10)에서 한다.
- Converter에는 이전 메시지를 고치지 않고 `build_feedback_message`로 만든 새 메시지를 덧붙인다
  (thinking 블록 제약, CLAUDE.md).
- 인용 검사(SERVICE.md 6절)는 M2(T17·T18)에서 붙인다.
"""

from j2a.graph.state import J2AState
from j2a.logging_setup import log_event
from j2a.tools.actionlint import validate_workflow

MAX_ATTEMPTS = 3
NO_RESULT_ERROR = "Converter가 변환 결과(ConvertResult)를 돌려주지 않았습니다."


def validator_node(state: J2AState) -> dict:
    """yml을 검증해 상태 변경분을 돌려준다."""
    result = state.get("result")
    errors = [NO_RESULT_ERROR] if result is None else validate_workflow(result.workflow_yaml)
    if not errors:
        log_event("validation.result", passed=True, attempts=state.get("attempts", 0))
        return {"validation_errors": []}
    attempts = state.get("attempts", 0) + 1
    log_event("validation.result", passed=False, errors=errors, attempts=attempts)
    return {"validation_errors": errors, "attempts": attempts}


def build_feedback_message(errors: list[str]) -> str:
    """검증 오류를 Converter에 덧붙일 새 사용자 메시지로 만든다."""
    lines = "\n".join(f"- {e}" for e in errors)
    return (
        "actionlint 검증에 실패했다. 아래 오류를 고쳐서 전체 결과를 같은 스키마로 다시 돌려줘. "
        "오류 위치는 `줄:열`이다.\n"
        f"{lines}"
    )

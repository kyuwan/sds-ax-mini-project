"""Validator 코드 노드: Converter 결과를 actionlint와 인용 검사로 검증한다 (SERVICE.md 4.4절).

- actionlint와 인용 검사(SERVICE.md 6절)를 둘 다 돌리고 오류를 합친다. 한 번의 재시도에서
  두 종류의 오류를 함께 고치게 하기 위해서다.
- 통과하면 `validation_errors`를 비운다. 실패하면 오류를 담고 `attempts`를 1 늘린다.
  3회 초과 판정과 Converter로 되돌리는 라우팅은 그래프 조립(builder.py)에서 한다.
- Converter에는 이전 메시지를 고치지 않고 `build_feedback_message`로 만든 새 메시지를 덧붙인다
  (thinking 블록 제약, CLAUDE.md).
- 인용 검사에는 상태의 마스킹된 Jenkinsfile을 쓴다. Converter가 본 텍스트와 같아야 줄 번호가 맞는다.
"""

import yaml

from j2a.citation import check_citations, check_edited_workflow, load_workflow, reanchor_citations
from j2a.graph.state import J2AState
from j2a.logging_setup import log_event
from j2a.tools.actionlint import validate_workflow

MAX_ATTEMPTS = 3
NO_RESULT_ERROR = "Converter가 변환 결과(ConvertResult)를 돌려주지 않았습니다."
ACTIONLINT_TAG = "[actionlint]"
CITATION_TAG = "[인용]"


def validate_result(state: J2AState) -> list[str]:
    """변환 결과를 검증해 오류 목록을 돌려준다. 각 오류 앞에는 검사 종류 태그가 붙는다."""
    result = state.get("result")
    if result is None:
        return [NO_RESULT_ERROR]
    lint = validate_workflow(result.workflow_yaml)
    cites = check_citations(
        result, state.get("jenkinsfile") or "", shared_lib=state.get("shared_lib")
    )
    return [f"{ACTIONLINT_TAG} {e}" for e in lint] + [f"{CITATION_TAG} {e}" for e in cites]


def _reanchored(state: J2AState) -> dict:
    """배열 번호가 밀린 인용을 바로잡은 결과 (UI 줄별 출처가 맞는 step을 가리키도록)."""
    result = state.get("result")
    if result is None:
        return {}
    try:
        doc = load_workflow(result.workflow_yaml)
    except yaml.YAMLError:
        return {}
    fixed = reanchor_citations(result.citations, doc)
    if fixed == result.citations:
        return {}
    return {"result": result.model_copy(update={"citations": fixed})}


def validator_node(state: J2AState) -> dict:
    """yml을 검증해 상태 변경분을 돌려준다."""
    update = _reanchored(state)
    errors = validate_result({**state, **update})
    if not errors:
        log_event("validation.result", passed=True, attempts=state.get("attempts", 0))
        return {**update, "validation_errors": []}
    attempts = state.get("attempts", 0) + 1
    log_event("validation.result", passed=False, errors=errors, attempts=attempts)
    return {**update, "validation_errors": errors, "attempts": attempts}


def build_feedback_message(errors: list[str]) -> str:
    """검증 오류를 Converter에 덧붙일 새 사용자 메시지로 만든다."""
    lines = "\n".join(f"- {e}" for e in errors)
    return (
        "검증에 실패했다. 아래 오류를 모두 고쳐서 전체 결과를 같은 스키마로 다시 돌려줘.\n"
        f"- {ACTIONLINT_TAG} 오류의 위치는 yml의 `줄:열`이다.\n"
        f"- {CITATION_TAG} 오류는 `yaml_path`와 인용(`파일:줄`) 문제다. 인용을 고치거나, "
        "근거가 없는 값이면 지우고 TODO로 남긴다.\n\n"
        f"오류 목록:\n{lines}"
    )


EDIT_TAG = "[수정 검증]"


def review_validator_node(state: J2AState) -> dict:
    """사람이 승인 화면에서 고친 yml을 검증한다 (SERVICE.md 3.2절 수정).

    actionlint, `uses` allowlist, `secrets.*` 이름 규칙, `runs-on` 라벨만 본다.
    사람이 바꾼 값은 출처 근거
    검사에서 빼고 `edited_paths`로 남긴다. 결과와 관계없이 Human Review로 돌아가고
    `attempts`는 늘리지 않는다.
    """
    result = state["result"]
    lint = validate_workflow(result.workflow_yaml)
    rule_errors, kept, edited = check_edited_workflow(
        result, state.get("jenkinsfile") or "", shared_lib=state.get("shared_lib")
    )
    errors = [f"{ACTIONLINT_TAG} {e}" for e in lint] + [f"{EDIT_TAG} {e}" for e in rule_errors]
    log_event("review.edit_validated", passed=not errors, errors=errors, edited=len(edited))
    return {
        "edit_errors": errors,
        "edited_paths": edited,
        "result": result.model_copy(update={"citations": kept}),
    }

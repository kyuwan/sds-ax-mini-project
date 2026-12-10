"""실패 보고서 노드: Validator가 3회 모두 실패했을 때 보고서를 남긴다 (SERVICE.md 3.1절).

3회 모두 실패한 결과는 보고서만 남기고 PR로 만들 수 없다.
"""

from j2a.graph.state import J2AState
from j2a.masking import mask


def build_failure_report(state: J2AState) -> str:
    """시도 횟수, 마지막 검증 오류, 마지막 결과의 TODO·미변환 항목을 담은 보고서를 만든다."""
    attempts = state.get("attempts", 0)
    lines = [
        f"# 변환 실패: 검증을 {attempts}회 시도했지만 통과하지 못했습니다.",
        "이 결과는 PR로 만들 수 없습니다.",
        "",
        "## 마지막 검증 오류",
    ]
    lines += [f"- {e}" for e in state.get("validation_errors") or []] or ["- (없음)"]
    result = state.get("result")
    if result is not None:
        if result.todos:
            lines += ["", "## TODO"] + [f"- {t}" for t in result.todos]
        if result.unconverted:
            lines += ["", "## 미변환 항목"]
            lines += [f"- {u.item}: {u.reason}" for u in result.unconverted]
        lines += ["", "## 마지막 yml", "```yaml", result.workflow_yaml.rstrip("\n"), "```"]
    return mask("\n".join(lines))


def failure_report_node(state: J2AState) -> dict:
    return {"answer": build_failure_report(state)}

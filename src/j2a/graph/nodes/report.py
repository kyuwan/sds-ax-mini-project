"""변환 보고서 (SERVICE.md 3.1절).

성공과 실패 모두 같은 다섯 항목으로 만든다. 비어 있는 항목은 "없음"으로 적는다.
  1. 변환 항목과 출처  2. TODO  3. 미변환 항목과 이유  4. 등록해야 할 secret
  5. 검증 결과(시도 횟수)
3회 모두 실패한 결과는 보고서만 남기고 PR로 만들 수 없다. 실패 보고서에는 마지막 yml도 붙인다.
보고서는 화면·파일로 나가므로 마지막에 마스킹한다.
"""

from j2a.graph.state import J2AState
from j2a.logging_setup import log_event
from j2a.masking import mask

SECTION_ITEMS = "변환 항목과 출처"
SECTION_TODOS = "TODO"
SECTION_UNCONVERTED = "미변환 항목과 이유"
SECTION_SECRETS = "등록해야 할 secret"
SECTION_VALIDATION = "검증 결과"
SECTION_EDITED = "사람이 수정한 값"  # 승인 화면에서 yml을 고쳤을 때만 붙는다
SECTIONS = (SECTION_ITEMS, SECTION_TODOS, SECTION_UNCONVERTED, SECTION_SECRETS, SECTION_VALIDATION)
NONE = "- 없음"
MAX_CELL = 80


def _cell(text: str) -> str:
    """표 칸에 넣을 수 있게 한 줄로 줄이고 `|`를 이스케이프한다."""
    lines = text.strip().splitlines() or [""]
    cell = lines[0] + (" …" if len(lines) > 1 else "")
    if len(cell) > MAX_CELL:
        cell = cell[: MAX_CELL - 1] + "…"
    return cell.replace("|", "\\|")


def _bullets(items: list[str]) -> list[str]:
    return [f"- {i}" for i in items] or [NONE]


def build_report(state: J2AState) -> str:
    """상태로 변환 보고서(markdown)를 만든다. 검증 오류가 남아 있으면 실패 보고서다."""
    result = state.get("result")
    errors = state.get("validation_errors") or []
    attempts = state.get("attempts", 0)
    passed = not errors and result is not None

    if passed:
        lines = ["# 변환 보고서"]
    else:
        lines = [
            f"# 변환 실패: 검증을 {attempts}회 시도했지만 통과하지 못했습니다.",
            "이 결과는 PR로 만들 수 없습니다.",
        ]

    lines += ["", f"## {SECTION_ITEMS}"]
    if result is not None and result.citations:
        lines += ["| yml 경로 | 값 | 출처 |", "|---|---|---|"]
        lines += [
            f"| `{_cell(c.yaml_path)}` | {_cell(c.value)} | `{_cell(c.source)}` |"
            for c in result.citations
        ]
    else:
        lines.append(NONE)

    lines += ["", f"## {SECTION_TODOS}"] + _bullets(result.todos if result else [])
    lines += ["", f"## {SECTION_UNCONVERTED}"]
    lines += _bullets([f"{u.item}: {u.reason}" for u in result.unconverted] if result else [])
    lines += ["", f"## {SECTION_SECRETS}"]
    lines += _bullets(result.secrets_to_register if result else [])

    lines += ["", f"## {SECTION_VALIDATION}"]
    if passed:
        # 통과한 시도까지 센다: attempts는 실패 횟수다
        lines.append(f"- actionlint·인용 검사 통과 (시도 {attempts + 1}회)")
    else:
        lines.append(f"- 실패 (시도 {attempts}회). 마지막 검증 오류:")
        lines += [f"  - {e}" for e in errors] or ["  - (없음)"]
        if result is not None:
            yml = result.workflow_yaml.rstrip("\n")
            lines += ["", "## 마지막 yml", "```yaml", yml, "```"]
    lines += _edited_section(state)
    return mask("\n".join(lines))


def _edited_section(state: J2AState) -> list[str]:
    """승인 화면에서 yml을 고쳤을 때만 붙는 항목 (SERVICE.md 3.2·6.1절)."""
    edited = state.get("edited_paths") or []
    edit_errors = state.get("edit_errors") or []
    if not edited and not edit_errors:
        return []
    lines = ["", f"## {SECTION_EDITED}"]
    lines.append("- 출처: 승인 화면에서 결정자가 고친 값입니다(출처 근거 검사 제외).")
    lines += [f"- `{_cell(p)}`" for p in edited] or ["- (값 변경 없음)"]
    if edit_errors:
        lines.append("- 수정 검증 실패:")
        lines += [f"  - {e}" for e in edit_errors]
    else:
        lines.append(
            "- 수정 검증(actionlint, `uses` allowlist, secret 이름 규칙, `runs-on` 라벨) 통과"
        )
    return lines


def failure_report_node(state: J2AState) -> dict:
    log_event("convert.failed", attempts=state.get("attempts", 0))
    return {"answer": build_report(state)}

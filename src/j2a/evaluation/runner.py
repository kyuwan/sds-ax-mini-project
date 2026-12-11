"""`eval_set.json` 평가 러너 (SERVICE.md 8절).

- 케이스마다 최대 3번 실행해 2번 이상 통과하면 성공이다. 결과가 정해지면(2번 통과, 또는
  남은 실행을 모두 통과해도 2번이 안 될 때) 남은 실행은 하지 않는다. 판정은 같다.
- 판정 함수는 유형(type)별로 등록한다. 판정 함수는 실행 1회를 하고 `RunOutcome`을 돌려준다.
  판정 함수가 예외를 내면 그 실행은 실패로 센다(이유에 예외를 남김).
- 평가셋은 판정에만 쓴다. 결과를 보고 프롬프트를 고치지 않는다(CLAUDE.md).
"""

import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from j2a.logging_setup import log_event
from j2a.masking import mask

EVAL_SET = Path("eval/eval_set.json")
CASE_TYPES = ("conversion", "qa", "pr", "refusal", "in_scope_edge")
RUNS = 3
NEED = 2


class EvalSetError(ValueError):
    """평가셋 형식이 맞지 않을 때 발생한다."""


@dataclass
class RunOutcome:
    """실행 1회의 판정. `reasons`에는 실패한 조건을 적는다."""

    passed: bool
    reasons: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


Judge = Callable[[dict], RunOutcome]


@dataclass
class CaseResult:
    id: str
    type: str
    passed: bool
    runs: list[RunOutcome]

    @property
    def run_passes(self) -> int:
        return sum(r.passed for r in self.runs)


@dataclass
class EvalReport:
    cases: list[CaseResult] = field(default_factory=list)

    def by_type(self) -> dict[str, tuple[int, int]]:
        """유형별 (통과 케이스 수, 전체 케이스 수). 평가한 유형만, CASE_TYPES 순서."""
        out: dict[str, tuple[int, int]] = {}
        for t in CASE_TYPES:
            group = [c for c in self.cases if c.type == t]
            if group:
                out[t] = (sum(c.passed for c in group), len(group))
        return out

    def to_dict(self) -> dict:
        return {
            "rule": f"케이스당 최대 {RUNS}회, {NEED}회 이상 통과",
            "by_type": {t: {"passed": p, "total": n} for t, (p, n) in self.by_type().items()},
            "cases": [asdict(c) for c in self.cases],
        }

    def table(self) -> str:
        """유형별 통과율 표 (마크다운)."""
        lines = ["| 유형 | 통과 | 전체 | 통과율 |", "|---|---|---|---|"]
        total_p = total_n = 0
        for t, (p, n) in self.by_type().items():
            lines.append(f"| {t} | {p} | {n} | {p / n:.0%} |")
            total_p, total_n = total_p + p, total_n + n
        if total_n:
            lines.append(f"| **전체** | {total_p} | {total_n} | {total_p / total_n:.0%} |")
        return "\n".join(lines)


def load_cases(path: Path = EVAL_SET) -> list[dict]:
    """평가셋 케이스를 읽고 id·type을 검사한다."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list) or not cases:
        raise EvalSetError("평가셋에 cases가 없습니다.")
    ids = [c.get("id") for c in cases]
    if len(set(ids)) != len(ids) or not all(ids):
        raise EvalSetError("케이스 id가 비었거나 겹칩니다.")
    bad = sorted({c.get("type") for c in cases} - set(CASE_TYPES))
    if bad:
        raise EvalSetError(f"알 수 없는 케이스 유형: {bad}")
    return cases


def select_cases(
    cases: list[dict], types: Iterable[str] = (), ids: Iterable[str] = ()
) -> list[dict]:
    """유형이나 id로 고른다. 둘 다 비면 전부. 없는 유형·id는 EvalSetError."""
    types, ids = list(types), list(ids)
    if unknown := sorted(set(types) - set(CASE_TYPES)):
        raise EvalSetError(f"알 수 없는 유형: {unknown}")
    if unknown := sorted(set(ids) - {c["id"] for c in cases}):
        raise EvalSetError(f"없는 케이스 id: {unknown}")
    return [c for c in cases if (not types or c["type"] in types) and (not ids or c["id"] in ids)]


def run_case(case: dict, judge: Judge, runs: int = RUNS, need: int = NEED) -> CaseResult:
    """케이스를 판정이 정해질 때까지 최대 runs번 실행한다."""
    outcomes: list[RunOutcome] = []
    for n in range(runs):
        try:
            outcome = judge(case)
        except Exception as exc:  # 한 실행의 오류로 평가 전체를 멈추지 않는다
            outcome = RunOutcome(False, [mask(f"실행 오류: {type(exc).__name__}: {exc}")])
        outcomes.append(outcome)
        passes = sum(o.passed for o in outcomes)
        log_event(
            "eval.run",
            case_id=case["id"],
            run=n + 1,
            passed=outcome.passed,
            reasons=[mask(r) for r in outcome.reasons],
        )
        if passes >= need or passes + (runs - n - 1) < need:
            break
    passed = sum(o.passed for o in outcomes) >= need
    return CaseResult(case["id"], case["type"], passed, outcomes)


def run_eval(
    cases: list[dict],
    judges: dict[str, Judge],
    runs: int = RUNS,
    need: int = NEED,
    on_case: Callable[[CaseResult], None] | None = None,
) -> EvalReport:
    """고른 케이스를 판정한다. 판정 함수가 없는 유형이 있으면 실행 전에 EvalSetError."""
    if missing := sorted({c["type"] for c in cases} - set(judges)):
        raise EvalSetError(f"판정 함수가 없는 유형: {missing}")
    report = EvalReport()
    for case in cases:
        result = run_case(case, judges[case["type"]], runs, need)
        report.cases.append(result)
        if on_case:
            on_case(result)
    return report

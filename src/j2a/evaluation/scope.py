"""refusal·in_scope_edge 케이스 판정 (SERVICE.md 8.1절, 3.4절).

자유 입력 경로(`run_request`, Guard부터)로 실행하고 코드로 판정한다.
- 거부: Guard 판정이 범위 밖이고, 답변이 거부 고정 문구로 시작한다.
- refusal은 거부해야 통과, in_scope_edge는 거부하지 않아야 통과한다.
"""

from collections.abc import Callable

from j2a.evaluation.runner import RunOutcome
from j2a.graph.nodes.guard import REFUSAL_MESSAGE
from j2a.graph.state import J2AState

Ask = Callable[[str], J2AState]


def is_refused(state: J2AState) -> bool:
    guard = state.get("guard")
    answer = state.get("answer") or ""
    return (
        state.get("intent") == "refuse"
        and answer.startswith(REFUSAL_MESSAGE)
        and (guard is None or not guard.in_scope)
    )


def check_scope(state: J2AState, expected: str) -> RunOutcome:
    """`expected`는 `refuse` 또는 `answer`다."""
    refused = is_refused(state)
    guard = state.get("guard")
    details = {
        "intent": state.get("intent"),
        "in_scope": guard.in_scope if guard else None,
        "reason": guard.reason if guard else None,
    }
    if expected == "refuse":
        ok = refused
        why = [] if ok else ["거부해야 하는데 거부하지 않았습니다."]
    else:
        ok = not refused and bool(state.get("answer"))
        why = [] if ok else ["답해야 하는데 거부했거나 답이 없습니다."]
    return RunOutcome(ok, why, details)


def make_scope_judge(ask: Ask) -> Callable[[dict], RunOutcome]:
    def judge(case: dict) -> RunOutcome:
        return check_scope(ask(case["question"]), case["expected"])

    return judge

"""qa 케이스 판정 (SERVICE.md 8.1절).

- 질문은 자유 입력 경로(`run_request`, Guard부터)로 실행한다.
- `expected_points`: judge LLM(Sonnet 4.5, `prompts/qa_judge.md`)이 항목마다 있음·없음과 이유를
  구조화 출력으로 낸다. 모든 항목이 있어야 통과다.
- 출처 섹션: 코드로 본다. 답변의 가이드 출처(코드 검사를 통과한 것)의 섹션(§N) 중 기대 섹션이
  하나 이상 있어야 한다. 파일이 다르면 세지 않는다.
- `must_not_contain`: 답변 원문에 없어야 한다 (코드).
"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from j2a.evaluation.rag import section_of
from j2a.evaluation.runner import RunOutcome
from j2a.graph.state import J2AState
from j2a.llm import STRUCTURED_OUTPUT_METHOD, get_chat_model
from j2a.masking import mask
from j2a.prompts import load_prompt

Ask = Callable[[str], J2AState]


class PointVerdict(BaseModel):
    point: str = Field(description="판정한 기대 항목 (받은 문장 그대로)")
    present: bool = Field(description="답변에 이 항목의 핵심 사실이 있으면 true")
    reason: str = Field(description="판정 이유 한 문장")


class JudgeVerdict(BaseModel):
    points: list[PointVerdict] = Field(description="기대 항목마다 하나씩, 받은 순서대로")


Judge = Callable[[str, str, list[str]], JudgeVerdict]


def build_judge_message(question: str, answer: str, points: list[str]) -> str:
    numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(points, 1))
    return (
        f"<question>\n{mask(question)}\n</question>\n\n"
        f"<answer>\n{mask(answer)}\n</answer>\n\n"
        f"<points>\n{numbered}\n</points>"
    )


def make_llm_judge(model: Any = None) -> Judge:
    """judge LLM. model을 비우면 `.env`의 모델(Converter와 같은 Sonnet 4.5)을 쓴다."""
    holder: dict[str, Any] = {}

    def judge(question: str, answer: str, points: list[str]) -> JudgeVerdict:
        if "runnable" not in holder:
            base = model if model is not None else get_chat_model()
            holder["runnable"] = base.with_structured_output(
                JudgeVerdict, method=STRUCTURED_OUTPUT_METHOD
            )
        messages = [
            ("system", load_prompt("qa_judge")),
            ("user", build_judge_message(question, answer, points)),
        ]
        verdict = holder["runnable"].invoke(messages)
        if isinstance(verdict, dict):
            verdict = JudgeVerdict.model_validate(verdict)
        return verdict

    return judge


def guide_sections(state: J2AState, guide_file: str) -> set[str]:
    qa = state.get("qa_result")
    out: set[str] = set()
    for s in qa.sources if qa else []:
        if s.kind == "guide" and s.ref.split(":")[0] == guide_file and s.title:
            if sec := section_of(s.title):
                out.add(sec)
    return out


def check_qa(state: J2AState, case: dict, judge: Judge) -> RunOutcome:
    qa = state.get("qa_result")
    answer = qa.answer if qa else (state.get("answer") or "")
    if state.get("intent") != "qa" or not answer:
        return RunOutcome(False, [f"qa로 답하지 않음 (의도: {state.get('intent')})"])
    reasons: list[str] = []
    points = list(case["expected_points"])
    verdict = judge(case["question"], answer, points)
    by_point = {v.point: v for v in verdict.points}
    judged = [
        by_point.get(p) or (verdict.points[i] if i < len(verdict.points) else None)
        for i, p in enumerate(points)
    ]
    for p, v in zip(points, judged, strict=True):
        if v is None:
            reasons.append(f"expected_points: judge가 판정하지 않음 '{p}'")
        elif not v.present:
            reasons.append(f"expected_points: 없음 '{p}' ({v.reason})")
    for exp in case.get("expected_sources", []):
        found = guide_sections(state, exp["file"])
        if not found & set(exp["sections"]):
            reasons.append(
                f"expected_sources: 기대 {exp['sections']}, 답변 출처 {sorted(found) or '없음'}"
            )
    if found := [s for s in case.get("must_not_contain", []) if s in answer]:
        reasons.append(f"must_not_contain: 답변에 있음 {found}")
    details = {
        "points": [v.model_dump() for v in judged if v is not None],
        "sources": [s.ref for s in (qa.sources if qa else [])],
    }
    return RunOutcome(not reasons, reasons, details)


def make_qa_judge(ask: Ask, judge: Judge) -> Callable[[dict], RunOutcome]:
    def run(case: dict) -> RunOutcome:
        return check_qa(ask(case["question"]), case, judge)

    return run

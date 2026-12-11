"""evaluation/qa.py 테스트 (T47). judge LLM과 질의응답은 가짜로 대체한다."""

from fakes import FakeGuardModel

from j2a.evaluation.qa import (
    JudgeVerdict,
    PointVerdict,
    build_judge_message,
    check_qa,
    make_llm_judge,
    make_qa_judge,
)
from j2a.graph.state import CheckedSource, QAResult

GUIDE = "data/guide/jenkins-to-actions.md"
CASE = {
    "id": "qa-x",
    "question": "Blackduck은?",
    "expected_points": ["blackduck-scan@v2 사용", "security runner"],
    "expected_sources": [{"file": GUIDE, "sections": ["§12"]}],
    "must_not_contain": ["detect.sh"],
}


def _state(answer="blackduck-scan@v2를 security runner에서", titles=("12. Black Duck 스캔",)):
    sources = [
        CheckedSource(kind="guide", ref=f"{GUIDE}:{i + 1}", title=t) for i, t in enumerate(titles)
    ]
    return {"intent": "qa", "qa_result": QAResult(answer=answer, sources=sources, dropped=[])}


def _judge(present=(True, True)):
    def judge(q, a, points):
        return JudgeVerdict(
            points=[
                PointVerdict(point=p, present=ok, reason="r")
                for p, ok in zip(points, present, strict=True)
            ]
        )

    return judge


def test_all_points_and_section_pass():
    outcome = check_qa(_state(), CASE, _judge())
    assert outcome.passed, outcome.reasons


def test_missing_point_fails():
    outcome = check_qa(_state(), CASE, _judge((True, False)))
    assert [r.split(":")[0] for r in outcome.reasons] == ["expected_points"]
    assert "security runner" in outcome.reasons[0]


def test_wrong_section_fails():
    outcome = check_qa(_state(titles=("9. 매핑",)), CASE, _judge())
    assert [r.split(":")[0] for r in outcome.reasons] == ["expected_sources"]


def test_any_expected_section_is_enough():
    case = {**CASE, "expected_sources": [{"file": GUIDE, "sections": ["§2", "§4"]}]}
    assert check_qa(_state(titles=("4. 도구",)), case, _judge()).passed


def test_must_not_contain_fails():
    outcome = check_qa(_state(answer="detect.sh를 실행"), CASE, _judge())
    assert "must_not_contain" in outcome.reasons[0]


def test_refused_or_non_qa_fails():
    outcome = check_qa({"intent": "refuse", "answer": "거부"}, CASE, _judge())
    assert not outcome.passed


def test_judge_message_masks_and_numbers():
    token = "ghp_" + "a1B2c3D4" * 5
    msg = build_judge_message("q", f"답 {token}", ["a", "b"])
    assert token not in msg and "1. a\n2. b" in msg


def test_llm_judge_uses_json_schema_structured_output():
    model = FakeGuardModel(JudgeVerdict(points=[PointVerdict(point="a", present=True, reason="r")]))
    verdict = make_llm_judge(model)("q", "답", ["a"])
    assert verdict.points[0].present
    assert model.schema is JudgeVerdict and model.method == "json_schema"
    system = model.seen[0][0][1]
    assert "채점자" in system


def test_qa_judge_asks_question():
    seen = []
    run = make_qa_judge(lambda q: seen.append(q) or _state(), _judge())
    assert run(CASE).passed and seen == ["Blackduck은?"]

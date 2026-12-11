"""evaluation/runner.py 테스트 (T43). 가짜 판정 함수로 2/3 규칙을 확인한다."""

import json

import pytest

from j2a.evaluation.runner import (
    EVAL_SET,
    EvalSetError,
    RunOutcome,
    load_cases,
    run_case,
    run_eval,
    select_cases,
)


def _judge(results):
    """정해진 순서로 통과·실패를 내는 가짜 판정 함수. 호출 횟수를 센다."""
    seq = iter(results)

    def judge(case):
        judge.calls += 1
        r = next(seq)
        if isinstance(r, Exception):
            raise r
        return RunOutcome(r, [] if r else ["조건 불충족"])

    judge.calls = 0
    return judge


CASE = {"id": "c1", "type": "refusal"}


@pytest.mark.parametrize(
    "results, passed, calls",
    [
        ([True, True], True, 2),  # 2번 통과하면 멈춤
        ([True, False, True], True, 3),
        ([False, True, True], True, 3),
        ([False, False], False, 2),  # 남은 1번으로는 2번이 안 됨
        ([True, False, False], False, 3),
    ],
)
def test_two_of_three_rule(results, passed, calls):
    judge = _judge(results)
    result = run_case(CASE, judge)
    assert result.passed is passed
    assert judge.calls == calls == len(result.runs)


def test_judge_exception_counts_as_failed_run():
    judge = _judge([RuntimeError("ghp_" + "a1B2c3D4" * 5), True, True])
    result = run_case(CASE, judge)
    assert result.passed and result.run_passes == 2
    assert "실행 오류: RuntimeError" in result.runs[0].reasons[0]
    assert "a1B2c3D4" not in result.runs[0].reasons[0]  # 마스킹


def test_single_run_mode():
    assert run_case(CASE, _judge([True]), runs=1, need=1).passed
    assert not run_case(CASE, _judge([False]), runs=1, need=1).passed


def test_run_eval_by_type_and_table():
    cases = [
        {"id": "a", "type": "refusal"},
        {"id": "b", "type": "refusal"},
        {"id": "c", "type": "qa"},
    ]
    verdict = {"a": True, "b": False, "c": True}
    seen = []
    report = run_eval(
        cases,
        {t: (lambda case: RunOutcome(verdict[case["id"]])) for t in ("refusal", "qa")},
        on_case=lambda r: seen.append(r.id),
    )
    assert seen == ["a", "b", "c"]
    assert report.by_type() == {"qa": (1, 1), "refusal": (1, 2)}
    table = report.table()
    assert "| refusal | 1 | 2 | 50% |" in table and "| **전체** | 2 | 3 | 67% |" in table
    data = json.loads(json.dumps(report.to_dict(), ensure_ascii=False))
    assert data["by_type"]["refusal"] == {"passed": 1, "total": 2}


def test_run_eval_requires_judge_for_every_type():
    with pytest.raises(EvalSetError, match="판정 함수가 없는 유형"):
        run_eval([{"id": "a", "type": "pr"}], {})


def test_committed_eval_set_loads():
    cases = load_cases(EVAL_SET)
    counts = {t: sum(c["type"] == t for c in cases) for t in {c["type"] for c in cases}}
    assert counts == {"conversion": 5, "qa": 10, "pr": 3, "refusal": 5, "in_scope_edge": 4}


def test_jenkinsfile_from_points_to_existing_case():
    """`jenkinsfile_from`이 남아 있는 케이스만 가리키는지 (평가셋 축소 때 깨졌던 부분)."""
    cases = load_cases(EVAL_SET)
    ids = {c["id"] for c in cases}
    refs = [
        c["input"]["jenkinsfile_from"] for c in cases if "jenkinsfile_from" in c.get("input", {})
    ]
    assert all(ref in ids for ref in refs)


def test_select_cases():
    cases = load_cases(EVAL_SET)
    assert {c["type"] for c in select_cases(cases, types=["qa"])} == {"qa"}
    assert [c["id"] for c in select_cases(cases, ids=["pr-001"])] == ["pr-001"]
    assert len(select_cases(cases)) == len(cases)
    with pytest.raises(EvalSetError):
        select_cases(cases, types=["nope"])
    with pytest.raises(EvalSetError):
        select_cases(cases, ids=["nope-1"])


def test_load_cases_rejects_bad_files(tmp_path):
    for body in [
        {},
        {"cases": [{"id": "a", "type": "x"}]},
        {"cases": [{"id": "a", "type": "qa"}] * 2},
    ]:
        p = tmp_path / "e.json"
        p.write_text(json.dumps(body), encoding="utf-8")
        with pytest.raises(EvalSetError):
            load_cases(p)

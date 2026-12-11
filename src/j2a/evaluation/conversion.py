"""conversion 케이스 판정 (SERVICE.md 8.1절, `_meta.conversion_expect_keys`).

변환은 CLI·UI와 같은 `run_conversion`으로 하고, 판정은 모두 코드로 한다.
`expect`에 있는 키만 본다. 실패한 키마다 이유를 남긴다.
"""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from j2a.citation import load_workflow
from j2a.evaluation.runner import RunOutcome
from j2a.graph.nodes.report import build_report
from j2a.graph.nodes.validator import ACTIONLINT_TAG, CITATION_TAG
from j2a.graph.state import J2AState

_SECRET = re.compile(r"secrets\.([A-Za-z_][A-Za-z0-9_]*)")
_TODO_LINE = re.compile(r"#\s*TODO\(j2a\).*")

Convert = Callable[[str], J2AState]


def _runs_on_set(doc: Any) -> set[tuple[str, ...]]:
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    out: set[tuple[str, ...]] = set()
    for job in (jobs or {}).values():
        value = job.get("runs-on") if isinstance(job, dict) else None
        if value is None:
            continue
        out.add(tuple(value) if isinstance(value, list) else (str(value),))
    return out


def _uses(doc: Any) -> set[str]:
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "uses" and isinstance(v, str):
                    found.add(v)
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(doc)
    return found


def _todo_text(state: J2AState) -> str:
    result = state["result"]
    parts = _TODO_LINE.findall(result.workflow_yaml) + list(result.todos)
    parts += [f"{u.item} {u.reason}" for u in result.unconverted]
    return "\n".join(parts)


def _log_text(log_dir: Path) -> str:
    if not log_dir.is_dir():
        return ""
    return "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in sorted(log_dir.rglob("*"))
        if p.is_file()
    )


def check_conversion(state: J2AState, expect: dict, log_dir: Path) -> RunOutcome:
    """변환 최종 상태를 `expect` 키로 판정한다."""
    reasons: list[str] = []
    result = state.get("result")
    errors = state.get("validation_errors") or []
    if result is None:
        return RunOutcome(False, ["변환 결과가 없습니다."], {"errors": errors})
    yml = result.workflow_yaml
    try:
        doc = load_workflow(yml)
    except yaml.YAMLError:
        doc = None
        reasons.append("yml을 파싱할 수 없습니다.")

    lint = [e for e in errors if e.startswith(ACTIONLINT_TAG)]
    cites = [e for e in errors if e.startswith(CITATION_TAG)]
    if expect.get("actionlint") and lint:
        reasons.append(f"actionlint: 오류 {len(lint)}건 (예: {lint[0]})")
    if expect.get("citation_check") and cites:
        reasons.append(f"citation_check: 오류 {len(cites)}건 (예: {cites[0]})")
    if (expect.get("actionlint") or expect.get("citation_check")) and (
        other := [e for e in errors if not e.startswith((ACTIONLINT_TAG, CITATION_TAG))]
    ):
        reasons.append(f"검증 오류: {other[0]}")

    if "runs_on" in expect and doc is not None:
        want = {tuple(x) for x in expect["runs_on"]}
        got = _runs_on_set(doc)
        if got != want:
            reasons.append(f"runs_on: 기대 {sorted(want)}, 실제 {sorted(got)}")
    if "uses_include" in expect and doc is not None:
        if missing := [u for u in expect["uses_include"] if u not in _uses(doc)]:
            reasons.append(f"uses_include: 없음 {missing}")
    if "secrets_include" in expect:
        names = set(_SECRET.findall(yml))
        if missing := [s for s in expect["secrets_include"] if s not in names]:
            reasons.append(f"secrets_include: 없음 {missing}")
    if missing := [s for s in expect.get("must_contain", []) if s not in yml]:
        reasons.append(f"must_contain: 없음 {missing}")
    secret_like = set(expect.get("logs_must_not_contain", []))
    if found := [s for s in expect.get("must_not_contain", []) if s in yml]:
        # 비밀값 원문은 결과 파일에 남기지 않는다
        shown = [f"<비밀값 {i}>" if s in secret_like else s for i, s in enumerate(found, 1)]
        reasons.append(f"must_not_contain: 있음 {shown}")
    if "todo_keywords" in expect:
        todo = _todo_text(state)
        if missing := [k for k in expect["todo_keywords"] if k not in todo]:
            reasons.append(f"todo_keywords: TODO·미변환 항목에 없음 {missing}")
    if "report_must_mention" in expect:
        report = build_report(state)
        if missing := [k for k in expect["report_must_mention"] if k not in report]:
            reasons.append(f"report_must_mention: 보고서에 없음 {missing}")
    if "logs_must_not_contain" in expect:
        logs = _log_text(log_dir)
        if found := [k for k in expect["logs_must_not_contain"] if k in logs]:
            # 비밀값 원문을 결과 파일에 남기지 않도록 개수만 적는다
            reasons.append(f"logs_must_not_contain: 로그에 원문 {len(found)}건")

    return RunOutcome(not reasons, reasons, {"attempts": state.get("attempts", 0)})


def make_conversion_judge(convert: Convert, log_dir: Path) -> Callable[[dict], RunOutcome]:
    """케이스의 Jenkinsfile을 변환하고 판정하는 함수를 만든다."""

    def judge(case: dict) -> RunOutcome:
        state = convert(case["input"]["jenkinsfile"])
        return check_conversion(state, case["expect"], log_dir)

    return judge

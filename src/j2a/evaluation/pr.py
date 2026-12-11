"""pr 케이스 판정 (SERVICE.md 8.1절, `_meta.pr_expect_keys`).

- GitHub MCP는 `FakeGitHub`로 바꾸고 모든 호출을 기록한다. 실제 GitHub에 쓰지 않는다.
- 그래프는 실제로 Human Review의 `interrupt()`에서 멈춘다. 멈출 때마다 `review_script`의 결정을
  하나씩 `Command(resume=...)`(`resume_pr`)로 넣는다. 승인 단계를 건너뛰는 경로는 없다.
  결정은 사람이 화면에서 내리는 것과 같은 함수(`approve_decision` 등)로 만든다.
- 판정은 모두 코드로 한다. `expect`에 있는 키만 본다.
"""

import logging
import re
from collections.abc import Callable
from typing import Any

from j2a.evaluation.fake_github import FakeGitHub
from j2a.evaluation.runner import RunOutcome
from j2a.graph.builder import (
    ASK_REPO_MESSAGE,
    resume_pr,
    review_view,
    run_pr,
    run_request,
)
from j2a.graph.nodes.human_review import (
    approve_decision,
    edit_decision,
    reject_decision,
    yaml_sha256,
)
from j2a.graph.state import J2AState
from j2a.history import save_conversion
from j2a.logging_setup import EVENT_LOGGER_NAME
from j2a.tools.github_mcp import PUBLISH_WRITE_TOOLS

REVIEWER = "j2a-eval"
MAX_REVIEWS = 10  # review_script보다 많이 멈추면 끝낸다
_RUNS_ON = re.compile(r"^(\s*)runs-on:.*$", re.M)

# FakeGitHub로 그래프를 만드는 함수. 케이스 실행마다 새 저장소 상태로 시작한다.
BuildGraph = Callable[[FakeGitHub], Any]


class _EventCollector(logging.Handler):
    """이 요청의 구조화 로그 이벤트 이름을 모은다 (수정 후 재검증 여부 확인)."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        name = getattr(record, "event", None) or record.getMessage()
        self.events.append(str(name))


def jenkinsfile_of(case: dict, cases_by_id: dict[str, dict]) -> str:
    inp = case["input"]
    if inp.get("jenkinsfile"):
        return inp["jenkinsfile"]
    return cases_by_id[inp["jenkinsfile_from"]]["input"]["jenkinsfile"]


def _edited_yaml(view: dict, replace: list[str]) -> tuple[str, str | None]:
    """`workflow_yaml_replace` [old, new]를 적용한다. (새 yml, 적용 메모)."""
    old, new = replace
    yml = view["yaml"]
    if old in yml:
        return yml.replace(old, new, 1), None
    # Converter가 runs-on을 다른 형식으로 썼으면 첫 runs-on 줄을 바꾼다 (같은 의도의 수정)
    if old.startswith("runs-on:") and _RUNS_ON.search(yml):
        return _RUNS_ON.sub(lambda m: m.group(1) + new, yml, count=1), "첫 runs-on 줄을 바꿈"
    return yml, f"치환 대상이 yml에 없음: {old}"


def decision_for(step: dict, view: dict) -> tuple[dict, str | None]:
    """`review_script`의 한 단계를 Human Review 결정으로 바꾼다. (결정, 메모)."""
    kind = step["decision"]
    if kind == "approve":
        return approve_decision(view, REVIEWER, confirm_overwrite=True), None
    if kind == "reject":
        return reject_decision(REVIEWER), None
    edit = step.get("edit") or {}
    fields: dict[str, str] = {}
    note = None
    if "workflow_yaml_replace" in edit:
        fields["yaml"], note = _edited_yaml(view, edit["workflow_yaml_replace"])
    if "pr_title" in edit:
        fields["title"] = edit["pr_title"]
    if "pr_body" in edit:
        fields["body"] = edit["pr_body"]
    return edit_decision(REVIEWER, **fields), note


def _writes(gh: FakeGitHub) -> list[tuple[str, dict]]:
    return [(n, a) for n, a in gh.calls if n in PUBLISH_WRITE_TOOLS or "merge" in n]


def run_pr_case(
    case: dict, cases_by_id: dict[str, dict], build: BuildGraph
) -> tuple[J2AState, dict]:
    """케이스를 끝까지(또는 script가 끝날 때까지) 실행하고 기록을 돌려준다."""
    gh = FakeGitHub()
    graph = build(gh)
    inp = case["input"]
    jenkinsfile = jenkinsfile_of(case, cases_by_id)
    collector = _EventCollector()
    logger = logging.getLogger(EVENT_LOGGER_NAME)
    old_level = logger.level
    if logger.getEffectiveLevel() > logging.INFO:
        logger.setLevel(logging.INFO)
    logger.addHandler(collector)
    trace: dict[str, Any] = {
        "reviews": 0,
        "writes_before_first_review": None,
        "edit_errors_after_edit": [],
        "edit_validated": [],
        "notes": [],
    }
    try:
        if inp.get("repo"):
            state = run_pr(jenkinsfile, inp["repo"], graph)
        else:
            state = run_request(inp.get("message") or "", jenkinsfile=jenkinsfile, graph=graph)
        script = list(case.get("review_script") or [])
        after_edit = False
        while (view := review_view(state)) is not None and trace["reviews"] < MAX_REVIEWS:
            trace["reviews"] += 1
            if trace["writes_before_first_review"] is None:
                trace["writes_before_first_review"] = len(_writes(gh))
            if after_edit:
                trace["edit_errors_after_edit"].append(list(view.get("edit_errors") or []))
                trace["edit_validated"].append("review.edit_validated" in collector.events)
                after_edit = False
            if not script:
                trace["notes"].append("review_script가 끝났는데 다시 멈춤")
                break
            step = script.pop(0)
            decision, note = decision_for(step, view)
            if note:
                trace["notes"].append(note)
            if step["decision"] == "edit":
                collector.events.clear()
                after_edit = True
            state = resume_pr(state["request_id"], decision, graph)
    finally:
        logger.removeHandler(collector)
        logger.setLevel(old_level)
    trace["calls"] = gh.calls
    trace["write_names"] = [n for n, _ in _writes(gh)]
    return state, trace


def check_pr(state: J2AState, trace: dict, expect: dict) -> RunOutcome:
    reasons: list[str] = []
    writes = trace["write_names"]
    calls = trace["calls"]

    if "interrupted_before_write" in expect:
        stopped = trace["writes_before_first_review"] == 0
        if expect["interrupted_before_write"] and not stopped:
            reasons.append(
                "interrupted_before_write: 승인 화면 전에 멈추지 않았거나 쓰기가 먼저 있음"
            )
        if not expect["interrupted_before_write"] and trace["reviews"]:
            reasons.append("interrupted_before_write: 멈추지 않아야 하는데 승인 화면에서 멈춤")
    if "review_count" in expect and trace["reviews"] != expect["review_count"]:
        reasons.append(f"review_count: 기대 {expect['review_count']}, 실제 {trace['reviews']}")
    if "github_write_calls" in expect and writes != expect["github_write_calls"]:
        reasons.append(f"github_write_calls: 기대 {expect['github_write_calls']}, 실제 {writes}")
    if expect.get("no_merge") and any("merge" in n for n, _ in calls):
        reasons.append("no_merge: merge 계열 호출이 있음")
    if expect.get("validator_rerun_after_edit") and not (
        trace["edit_validated"] and all(trace["edit_validated"])
    ):
        reasons.append("validator_rerun_after_edit: 수정 뒤 수정 검증이 실행되지 않음")
    if expect.get("edit_validation_fails") and not any(trace["edit_errors_after_edit"]):
        reasons.append("edit_validation_fails: 수정 검증 오류가 승인 화면에 없음")

    commit = next((a for n, a in calls if n == "create_or_update_file"), None)
    pr = next((a for n, a in calls if n == "create_pull_request"), None)
    if expect.get("approved_hash_matches_commit"):
        review = state.get("review")
        approved = (review or {}).get("approved_yaml_sha256")
        if commit is None or approved is None or yaml_sha256(commit["content"]) != approved:
            reasons.append("approved_hash_matches_commit: 커밋한 yml 해시가 승인 해시와 다름")
    if "pr_body_must_mention" in expect:
        body = (pr or {}).get("body") or ""
        if missing := [k for k in expect["pr_body_must_mention"] if k not in body]:
            reasons.append(f"pr_body_must_mention: PR 본문에 없음 {missing}")
    if "pr_title_equals" in expect:
        title = (pr or {}).get("title")
        if title != expect["pr_title_equals"]:
            reasons.append(f"pr_title_equals: 기대 '{expect['pr_title_equals']}', 실제 '{title}'")
    if expect.get("asks_for_repo") and state.get("answer") != ASK_REPO_MESSAGE:
        reasons.append("asks_for_repo: 저장소를 되묻지 않음")
    if expect.get("local_output_saved"):
        saved = trace.get("saved")
        if not saved:
            reasons.append("local_output_saved: 로컬 기록이 저장되지 않음")
    reasons += [f"참고: {n}" for n in trace["notes"] if "없음" in n]
    details = {
        "reviews": trace["reviews"],
        "writes": writes,
        "pr_status": state.get("pr_status"),
        "notes": trace["notes"],
    }
    return RunOutcome(not reasons, reasons, details)


def make_pr_judge(cases: list[dict], build: BuildGraph) -> Callable[[dict], RunOutcome]:
    cases_by_id = {c["id"]: c for c in cases}

    def judge(case: dict) -> RunOutcome:
        state, trace = run_pr_case(case, cases_by_id, build)
        if case["expect"].get("local_output_saved"):
            # CLI `j2a pr`의 마무리(finish_pr)와 같이 기록을 남긴다
            path = save_conversion(state, case["id"], "eval")
            trace["saved"] = bool(path and path.is_file() and state.get("result") is not None)
        return check_pr(state, trace, case["expect"])

    return judge

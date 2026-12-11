"""그래프 조립 (SERVICE.md 4.4절).

START → 입력 마스킹 → Guard(의도를 미리 정했으면 건너뜀) → 의도별 라우팅
  ├─ refuse → 거부 메시지 → END
  ├─ pr + 저장소 없음 → 저장소 되묻기 → END
  ├─ pr(Guard 판정) + 저장소 있음 → 안내(`j2a pr`·UI 변환 탭의 PR 만들기를 쓰라) → END
  ├─ pr(`j2a pr`이 미리 정함) → Converter ⇄ Validator → review_prepare → human_review ⏸
  ├─ pr(UI 변환 탭: 변환 결과를 가져옴) → Validator(다시 검증) ⇄ Converter → review_prepare → …
  │     승인 → pr_publisher → END / 수정 → review_validator → human_review / 거부 → END
  ├─ convert + Jenkinsfile 없음 → 안내(변환 명령을 쓰라) → END
  ├─ convert → Converter ⇄ Validator(최대 3회) → END / 실패 보고서 → END
  └─ qa → QA 에이전트(출처 검사) → END

`j2a convert`처럼 의도가 정해진 요청은 Guard LLM을 부르지 않는다. 라우팅은 모두 코드로 한다.
"""

import uuid
from dataclasses import dataclass
from typing import Literal

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from j2a.graph.agents.converter import build_converter, make_converter_node
from j2a.graph.agents.qa import make_qa_node
from j2a.graph.checkpoint import thread_config
from j2a.graph.nodes.guard import make_guard_node, refuse_node
from j2a.graph.nodes.human_review import (
    human_review_node,
    make_review_prepare_node,
    route_after_prepare,
)
from j2a.graph.nodes.pr_publisher import make_pr_publisher_node
from j2a.graph.nodes.report import failure_report_node
from j2a.graph.nodes.validator import MAX_ATTEMPTS, review_validator_node, validator_node
from j2a.graph.state import Intent, J2AState
from j2a.logging_setup import bind_request_id, log_event
from j2a.masking import MASK, mask


def mask_input_node(state: J2AState) -> dict:
    """진입 노드: 사용자 입력, Jenkinsfile, SL 파일을 한 번 마스킹한다.

    이후 노드는 마스킹된 값만 본다.
    """
    update: dict = {}
    masked = 0
    for key in ("user_input", "jenkinsfile"):
        value = state.get(key)
        if value is not None:
            update[key] = mask(value)
            masked += update[key].count(MASK) - value.count(MASK)
    lib = state.get("shared_lib")
    if lib:
        update["shared_lib"] = {name: mask(text) for name, text in lib.items()}
        masked += sum(update["shared_lib"][n].count(MASK) - t.count(MASK) for n, t in lib.items())
    log_event("input.masked", masked=masked)
    return update


ASK_REPO_MESSAGE = "어느 저장소에 PR을 만들까요? `owner/repo` 형식으로 저장소를 함께 알려 주세요."
PR_USE_COMMAND_MESSAGE = (
    "PR 생성은 승인 단계가 있어서 질문 창에서는 진행하지 않습니다. "
    "`j2a pr <Jenkinsfile> --repo owner/repo`나 UI 변환 탭의 PR 만들기를 쓰세요."
)
NEED_JENKINSFILE_MESSAGE = (
    "변환할 Jenkinsfile이 없습니다. `j2a convert <Jenkinsfile>`이나 UI 변환 탭을 쓰세요."
)

Route = Literal["guard", "refuse", "ask_repo", "notice", "converter", "validator", "qa"]


def route_after_mask(state: J2AState) -> Route:
    """의도가 미리 정해져 있으면 Guard를 건너뛴다.

    미리 정한 pr(`j2a pr`)은 저장소와 Jenkinsfile이 있으면 변환부터 진행한다.
    변환 결과를 가져온 pr(UI 변환 탭)은 다시 변환하지 않고 Validator에서 다시 검증한다.
    Guard가 판정한 pr은 승인 단계를 돌릴 checkpointer가 없으므로 안내로 끝낸다.
    """
    intent = state.get("intent")
    if not intent:
        return "guard"
    if intent == "pr":
        if not (state.get("repo") and state.get("jenkinsfile")):
            return "notice"
        return "validator" if state.get("result") is not None else "converter"
    return route_by_intent(state)


def route_by_intent(state: J2AState) -> Route:
    """의도와 입력으로 다음 노드를 고른다 (판정은 코드로)."""
    intent = state.get("intent")
    if intent == "refuse":
        return "refuse"
    if intent == "pr":
        return "notice" if state.get("repo") else "ask_repo"
    if intent == "convert":
        return "converter" if state.get("jenkinsfile") else "notice"
    return "qa"


def ask_repo_node(state: J2AState) -> dict:
    """저장소가 없는 PR 요청에 저장소를 되묻는다."""
    return {"answer": ASK_REPO_MESSAGE}


def notice_node(state: J2AState) -> dict:
    """지금 단계에서 처리할 수 없는 요청에 안내 메시지로 답한다."""
    message = PR_USE_COMMAND_MESSAGE if state.get("intent") == "pr" else NEED_JENKINSFILE_MESSAGE
    return {"answer": message}


def route_after_validation(
    state: J2AState,
) -> Literal["converter", "failure_report", "review_prepare", "__end__"]:
    """검증 결과로 다음 노드를 고른다 (판정은 코드로). 통과한 pr만 Human Review로 간다.

    UI 변환 탭에서 시작한 PR은 사람이 본 yml을 그대로 승인 화면에 올려야 하므로(3.2절),
    다시 검증에 실패하면 다시 변환하지 않고 실패 보고서로 끝낸다.
    """
    if not state.get("validation_errors"):
        return "review_prepare" if state.get("intent") == "pr" else END
    if state.get("pr_from_conversion"):
        return "failure_report"
    if state.get("attempts", 0) < MAX_ATTEMPTS:
        return "converter"
    return "failure_report"


def route_after_edit(state: J2AState) -> Literal["review_prepare", "human_review"]:
    """수정 검증 뒤: 이름도 바꿨으면 GitHub 확인부터 다시, 아니면 승인 화면으로 (실패해도)."""
    return "review_prepare" if state.get("pr_target") is None else "human_review"


def build_graph(
    converter_agent=None,
    guard_model=None,
    qa_node=None,
    checkpointer=None,
    github_review=None,
    github_publish=None,
):
    """그래프를 컴파일한다.

    - converter_agent를 비우면 Bedrock Converter를 쓴다.
    - guard_model을 비우면 Guard가 처음 불릴 때 Bedrock 모델을 만든다.
    - qa_node를 비우면 QA 에이전트 노드를 쓴다. 에이전트는 처음 불릴 때 만든다.
    - github_review를 비우면 review_prepare가 처음 불릴 때 읽기 전용 GitHub MCP 클라이언트를 만든다.
    - github_publish를 비우면 PR Publisher가 처음 불릴 때(승인 뒤) PR용 클라이언트를 만든다.
    - PR 경로는 `interrupt()`로 멈추므로 checkpointer가 있어야 한다.
    """
    agent = converter_agent if converter_agent is not None else build_converter()
    routes = {name: name for name in ("refuse", "ask_repo", "notice", "converter", "qa")}
    entry_routes = {"guard": "guard", "validator": "validator", **routes}
    graph = StateGraph(J2AState)
    graph.add_node("mask_input", mask_input_node)
    graph.add_node("guard", make_guard_node(guard_model))
    graph.add_node("refuse", refuse_node)
    graph.add_node("ask_repo", ask_repo_node)
    graph.add_node("notice", notice_node)
    graph.add_node("qa", qa_node or make_qa_node())
    graph.add_node("converter", make_converter_node(agent))
    graph.add_node("validator", validator_node)
    graph.add_node("failure_report", failure_report_node)
    graph.add_node("review_prepare", make_review_prepare_node(github_review))
    graph.add_node("human_review", human_review_node)
    graph.add_node("review_validator", review_validator_node)
    graph.add_node("pr_publisher", make_pr_publisher_node(github_publish))

    graph.add_edge(START, "mask_input")
    graph.add_conditional_edges("mask_input", route_after_mask, entry_routes)
    graph.add_conditional_edges("guard", route_by_intent, routes)
    for name in ("refuse", "ask_repo", "notice", "qa"):
        graph.add_edge(name, END)
    graph.add_edge("converter", "validator")
    graph.add_conditional_edges(
        "validator",
        route_after_validation,
        {
            "converter": "converter",
            "failure_report": "failure_report",
            "review_prepare": "review_prepare",
            END: END,
        },
    )
    graph.add_edge("failure_report", END)
    graph.add_conditional_edges(
        "review_prepare", route_after_prepare, {"human_review": "human_review", END: END}
    )
    graph.add_conditional_edges(
        "review_validator",
        route_after_edit,
        {"review_prepare": "review_prepare", "human_review": "human_review"},
    )
    graph.add_edge("pr_publisher", END)
    return graph.compile(checkpointer=checkpointer)


def initial_state(
    request_id: str,
    intent: Intent | None,
    user_input: str = "",
    jenkinsfile: str | None = None,
    shared_lib: dict[str, str] | None = None,
) -> J2AState:
    """그래프 시작 상태. 마스킹은 진입 노드가 한다."""
    return {
        "request_id": request_id,
        "intent": intent,
        "user_input": user_input,
        "jenkinsfile": jenkinsfile,
        "shared_lib": shared_lib or None,
        "repo": None,
        "guard": None,
        "result": None,
        "converter_messages": [],
        "validation_errors": [],
        "attempts": 0,
        "answer": None,
        "qa_result": None,
        "review": None,
        "pr_url": None,
        "pr_base": None,
        "pr_name": None,
        "pr_target": None,
        "pr_title": None,
        "pr_body": None,
        "edit_errors": [],
        "edited_paths": [],
        "review_notice": None,
        "pr_status": None,
        "pr_from_conversion": False,
    }


def _status(final: J2AState) -> str:
    if final.get("intent") == "pr" and final.get("pr_status"):
        return final["pr_status"]
    if final.get("intent") != "convert" or not final.get("jenkinsfile"):
        return "answered"
    passed = not final.get("validation_errors") and final.get("result") is not None
    return "passed" if passed else "failed"


def _invoke(graph, state: J2AState) -> J2AState:
    jenkinsfile = state.get("jenkinsfile") or ""
    with bind_request_id(state["request_id"]):
        log_event(
            "request.start",
            intent=state.get("intent") or "guard",
            jenkinsfile_lines=len(jenkinsfile.splitlines()),
            shared_lib_files=len(state.get("shared_lib") or {}),
        )
        final = graph.invoke(state, config=thread_config(state["request_id"]))
        log_event(
            "request.end",
            intent=final.get("intent"),
            status=_status(final),
            attempts=final.get("attempts", 0),
        )
    return final


def run_conversion(
    jenkinsfile: str,
    graph=None,
    request_id: str | None = None,
    shared_lib: dict[str, str] | None = None,
) -> J2AState:
    """Jenkinsfile 하나를 변환해 최종 상태를 돌려준다. CLI와 UI가 함께 쓴다.

    의도를 `convert`로 정해 넘기므로 Guard LLM을 부르지 않는다.
    `shared_lib`은 `load_shared_lib`로 읽은 SL 파일(경로 → 텍스트)이다.
    """
    graph = graph if graph is not None else build_graph()
    state = initial_state(
        request_id or str(uuid.uuid4()), "convert", jenkinsfile=jenkinsfile, shared_lib=shared_lib
    )
    return _invoke(graph, state)


def run_request(
    user_input: str,
    jenkinsfile: str | None = None,
    shared_lib: dict[str, str] | None = None,
    graph=None,
    request_id: str | None = None,
) -> J2AState:
    """자유 입력 요청 하나를 Guard부터 실행해 최종 상태를 돌려준다. `j2a ask`와 UI가 쓴다."""
    graph = graph if graph is not None else build_graph()
    state = initial_state(
        request_id or str(uuid.uuid4()),
        None,
        user_input=user_input,
        jenkinsfile=jenkinsfile,
        shared_lib=shared_lib,
    )
    return _invoke(graph, state)


def run_pr(
    jenkinsfile: str,
    repo: str,
    graph,
    base: str = "main",
    name: str | None = None,
    shared_lib: dict[str, str] | None = None,
    request_id: str | None = None,
) -> J2AState:
    """PR 요청을 시작해 승인 화면(`interrupt`)이나 끝까지 진행한다. `j2a pr`과 UI가 쓴다.

    graph는 checkpointer를 붙여 만든 것이어야 한다. 멈췄으면 결과에 `__interrupt__`가 있다.
    """
    state = initial_state(
        request_id or str(uuid.uuid4()), "pr", jenkinsfile=jenkinsfile, shared_lib=shared_lib
    )
    state.update(repo=repo, pr_base=base, pr_name=name)
    return _invoke(graph, state)


def run_pr_from_conversion(
    conversion: J2AState,
    repo: str,
    graph,
    base: str = "main",
    name: str | None = None,
    request_id: str | None = None,
) -> J2AState:
    """변환이 끝난 상태로 PR 요청을 시작한다. UI 변환 탭의 [PR 만들기]가 쓴다.

    사람이 화면에서 본 결과를 그대로 쓰려고 다시 변환하지 않는다. Jenkinsfile, SL 파일,
    변환 결과, Converter 대화 이력, 시도 횟수를 가져와 Validator부터 진행한다. 다시 검증해
    실패하면 다시 변환하지 않고 실패 보고서로 끝낸다(3.2절). 통과하면 Human Review에서 멈춘다.
    graph는 checkpointer를 붙여 만든 것이어야 한다.
    """
    state = initial_state(
        request_id or str(uuid.uuid4()),
        "pr",
        jenkinsfile=conversion.get("jenkinsfile"),
        shared_lib=conversion.get("shared_lib"),
    )
    state.update(
        repo=repo,
        pr_base=base,
        pr_name=name,
        result=conversion.get("result"),
        converter_messages=list(conversion.get("converter_messages") or []),
        attempts=conversion.get("attempts", 0),
        pr_from_conversion=True,
    )
    return _invoke(graph, state)


def resume_pr(request_id: str, decision: dict, graph) -> J2AState:
    """승인 화면에서 받은 결정을 넣어 이어 간다. 결정은 Human Review 노드가 코드로 검사한다."""
    with bind_request_id(request_id):
        log_event("review.resume", decision=str(decision.get("decision")))
        final = graph.invoke(Command(resume=decision), config=thread_config(request_id))
        log_event(
            "request.end",
            intent=final.get("intent"),
            status=_status(final),
            attempts=final.get("attempts", 0),
        )
    return final


@dataclass(frozen=True)
class PendingRequest:
    """승인 대기 요청 한 건 (`j2a resume` 목록, UI 승인 대기 탭)."""

    request_id: str
    repo: str
    requested_at: str  # 요청의 첫 checkpoint 시각 (ISO 8601, UTC)
    branch: str | None
    path: str | None


def list_pending(graph) -> list[PendingRequest]:
    """checkpointer에서 Human Review(`interrupt`)에 멈춰 있는 요청을 최신순으로 돌려준다.

    graph는 checkpointer를 붙여 만든 것이어야 한다. 멈춤 여부는 graph.get_state로 판단한다.
    """
    first_ts: dict[str, str] = {}
    for item in graph.checkpointer.list(None):
        configurable = item.config["configurable"]
        if configurable.get("checkpoint_ns"):
            continue
        # 목록은 최신순이므로 같은 thread의 마지막 항목이 첫 checkpoint다
        first_ts[configurable["thread_id"]] = item.checkpoint["ts"]
    pending = []
    for thread_id, ts in first_ts.items():
        snapshot = graph.get_state(thread_config(thread_id))
        if "human_review" not in snapshot.next or not snapshot.interrupts:
            continue
        values = snapshot.values
        target = values.get("pr_target") or {}
        pending.append(
            PendingRequest(
                request_id=thread_id,
                repo=mask(values.get("repo") or ""),
                requested_at=ts,
                branch=target.get("branch"),
                path=target.get("path"),
            )
        )
    return sorted(pending, key=lambda p: p.requested_at, reverse=True)


def load_pending(request_id: str, graph) -> J2AState | None:
    """승인 대기 요청의 현재 상태. `run_pr`·`resume_pr` 결과처럼 `__interrupt__`를 담는다.

    Human Review에 멈춰 있지 않으면 None.
    """
    snapshot = graph.get_state(thread_config(request_id))
    if "human_review" not in snapshot.next or not snapshot.interrupts:
        return None
    state = dict(snapshot.values)
    state["__interrupt__"] = list(snapshot.interrupts)
    return state  # type: ignore[return-value]


def review_view(final: J2AState) -> dict | None:
    """승인 화면에서 멈춰 있으면 화면 데이터, 끝났으면 None."""
    interrupts = final.get("__interrupt__")  # type: ignore[call-overload]
    return interrupts[0].value if interrupts else None

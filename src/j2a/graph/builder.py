"""변환 경로 그래프 조립 (SERVICE.md 4.4절).

START → 입력 마스킹 → Converter ⇄ Validator(최대 3회) → END
3회 모두 실패하면 실패 보고서 → END.
1단계에서는 Guard 없이 CLI가 의도(convert)를 정한다(SERVICE.md 13절).
"""

import uuid
from typing import Literal

from langgraph.graph import END, START, StateGraph

from j2a.graph.agents.converter import build_converter, make_converter_node
from j2a.graph.nodes.report import failure_report_node
from j2a.graph.nodes.validator import MAX_ATTEMPTS, validator_node
from j2a.graph.state import J2AState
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


def route_after_validation(state: J2AState) -> Literal["converter", "failure_report", "__end__"]:
    """검증 결과로 다음 노드를 고른다 (판정은 코드로)."""
    if not state.get("validation_errors"):
        return END
    if state.get("attempts", 0) < MAX_ATTEMPTS:
        return "converter"
    return "failure_report"


def build_graph(converter_agent=None, checkpointer=None):
    """변환 경로 그래프를 컴파일한다. converter_agent를 비우면 Bedrock Converter를 쓴다."""
    agent = converter_agent if converter_agent is not None else build_converter()
    graph = StateGraph(J2AState)
    graph.add_node("mask_input", mask_input_node)
    graph.add_node("converter", make_converter_node(agent))
    graph.add_node("validator", validator_node)
    graph.add_node("failure_report", failure_report_node)

    graph.add_edge(START, "mask_input")
    graph.add_edge("mask_input", "converter")
    graph.add_edge("converter", "validator")
    graph.add_conditional_edges(
        "validator",
        route_after_validation,
        {"converter": "converter", "failure_report": "failure_report", END: END},
    )
    graph.add_edge("failure_report", END)
    return graph.compile(checkpointer=checkpointer)


def run_conversion(
    jenkinsfile: str,
    graph=None,
    request_id: str | None = None,
    shared_lib: dict[str, str] | None = None,
) -> J2AState:
    """Jenkinsfile 하나를 변환 경로 그래프로 실행해 최종 상태를 돌려준다. CLI와 UI가 함께 쓴다.

    `shared_lib`은 `load_shared_lib`로 읽은 SL 파일(경로 → 텍스트)이다.
    """
    graph = graph if graph is not None else build_graph()
    request_id = request_id or str(uuid.uuid4())
    state: J2AState = {
        "request_id": request_id,
        "intent": "convert",
        "user_input": "",
        "jenkinsfile": jenkinsfile,
        "shared_lib": shared_lib or None,
        "repo": None,
        "result": None,
        "converter_messages": [],
        "validation_errors": [],
        "attempts": 0,
        "answer": None,
        "review": None,
        "pr_url": None,
    }
    with bind_request_id(request_id):
        log_event(
            "request.start",
            intent="convert",
            jenkinsfile_lines=len(jenkinsfile.splitlines()),
            shared_lib_files=len(shared_lib or {}),
        )
        final = graph.invoke(state)
        passed = not final.get("validation_errors") and final.get("result") is not None
        log_event(
            "request.end",
            status="passed" if passed else "failed",
            attempts=final.get("attempts", 0),
        )
    return final

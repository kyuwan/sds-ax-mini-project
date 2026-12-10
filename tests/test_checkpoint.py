"""SqliteSaver checkpointer 테스트 (T33).

Human Review 노드는 T34에서 만들므로, 여기서는 `interrupt()` 하나만 있는 테스트 전용 그래프에
실제 변환 결과(가짜 Converter로 만든 최종 상태)를 실어 멈춘 뒤, 연결을 닫고 새 연결·새 saver로
같은 `thread_id`에 `Command(resume=...)`를 넣어 이어 간다.
"""

import sqlite3

from fakes import fake_agent_model
from langchain_core.messages import AIMessage, BaseMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel
from test_graph import result_json, search_internal_guide

from j2a.graph import builder
from j2a.graph.agents.converter import build_converter
from j2a.graph.builder import build_graph, run_conversion
from j2a.graph.checkpoint import make_serializer, open_checkpointer, thread_config
from j2a.graph.nodes import validator as validator_mod
from j2a.graph.state import Citation, ConvertResult, J2AState

REQUEST_ID = "3f9a1c2e-7b4d-4e1a-9c3b-0123456789ab"
DECISION = {
    "decision": "approve",
    "approved_yaml_sha256": "0" * 64,
    "reviewer": "tester",
    "decided_at": "2026-12-10T00:00:00Z",
}


def converted_state(monkeypatch) -> J2AState:
    """가짜 Converter와 가짜 검증으로 변환을 끝낸 실제 최종 상태."""
    monkeypatch.setattr(validator_mod, "validate_workflow", lambda yml: [])
    monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
    agent = build_converter(model=fake_agent_model([result_json()]), tools=[search_internal_guide])
    state = run_conversion(
        "pipeline { agent any }", graph=build_graph(converter_agent=agent), request_id=REQUEST_ID
    )
    assert state["result"] is not None and not state["validation_errors"]
    return state


def review_graph(checkpointer):
    """승인 대기에서 멈추는 테스트 전용 그래프."""

    def review(state: J2AState) -> dict:
        decision = interrupt({"yaml": state["result"].workflow_yaml})
        return {"review": decision}

    graph = StateGraph(J2AState)
    graph.add_node("review", review)
    graph.add_edge(START, "review")
    graph.add_edge("review", END)
    return graph.compile(checkpointer=checkpointer)


def test_resume_in_new_saver_with_same_thread_id(tmp_path, monkeypatch):
    db = tmp_path / "checkpoints" / "j2a.sqlite"
    state = converted_state(monkeypatch)
    config = thread_config(REQUEST_ID)

    with open_checkpointer(db) as saver:
        paused = review_graph(saver).invoke(state, config=config)
    assert paused["__interrupt__"][0].value == {"yaml": "on: push\n"}
    assert db.is_file()

    # 새 연결·새 saver (프로세스를 다시 띄운 것과 같은 조건)
    with open_checkpointer(db) as saver:
        graph = review_graph(saver)
        snapshot = graph.get_state(config)
        assert snapshot.next == ("review",)
        restored = snapshot.values
        assert isinstance(restored["result"], ConvertResult)
        assert isinstance(restored["result"].citations[0], Citation)
        assert restored["result"] == state["result"]
        assert all(isinstance(m, BaseMessage) for m in restored["converter_messages"])
        assert len(restored["converter_messages"]) == len(state["converter_messages"])

        final = graph.invoke(Command(resume=DECISION), config=config)

    assert final["review"] == DECISION
    assert final["result"] == state["result"]
    with open_checkpointer(db) as saver:
        assert review_graph(saver).get_state(config).next == ()


def test_other_thread_id_does_not_see_state(tmp_path, monkeypatch):
    db = tmp_path / "j2a.sqlite"
    state = converted_state(monkeypatch)
    with open_checkpointer(db) as saver:
        review_graph(saver).invoke(state, config=thread_config(REQUEST_ID))
    with open_checkpointer(db) as saver:
        other = review_graph(saver).get_state(thread_config("other-request"))
    assert other.values == {}
    assert other.next == ()


def test_open_checkpointer_closes_connection(tmp_path):
    with open_checkpointer(tmp_path / "a" / "b.sqlite") as saver:
        conn = saver.conn
    try:
        conn.execute("select 1")
    except sqlite3.ProgrammingError:
        pass
    else:
        raise AssertionError("연결이 닫히지 않았습니다")


def test_open_checkpointer_uses_setting_path(tmp_path, monkeypatch):
    db = tmp_path / "from-env" / "j2a.sqlite"
    monkeypatch.setenv("CHECKPOINT_DB", str(db))
    with open_checkpointer() as saver:
        saver.setup()
    assert db.is_file()


class Foreign(BaseModel):
    """허용 목록에 없는 타입."""

    value: str


def test_serializer_restores_state_models_only():
    serde = make_serializer()
    result = ConvertResult(
        workflow_yaml="on: push\n",
        citations=[Citation(yaml_path="on", value="push", source="Jenkinsfile:1")],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    assert serde.loads_typed(serde.dumps_typed(result)) == result
    message = AIMessage(content="안녕")
    assert serde.loads_typed(serde.dumps_typed(message)) == message

    restored = serde.loads_typed(serde.dumps_typed(Foreign(value="x")))
    assert not isinstance(restored, Foreign)


def test_run_conversion_passes_request_id_as_thread_id(monkeypatch):
    seen = {}

    class Graph:
        def invoke(self, state, config=None):
            seen["config"] = config
            return {**state, "validation_errors": [], "result": None}

    builder.run_conversion("pipeline {}", graph=Graph(), request_id=REQUEST_ID)
    assert seen["config"] == {"configurable": {"thread_id": REQUEST_ID}}

"""logging_setup.py 테스트. 로그 경로는 conftest가 임시 폴더로 바꾼다."""

import json
import logging
from pathlib import Path

from fakes import fake_agent_model
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from typer.testing import CliRunner

from j2a import logging_setup
from j2a.cli import app
from j2a.graph.agents.converter import build_converter
from j2a.graph.builder import build_graph
from j2a.graph.nodes import validator as validator_mod
from j2a.logging_setup import LOG_FILE, bind_request_id, log_event, setup_logging

FIXTURE = Path(__file__).parent / "fixtures" / "Jenkinsfile.secret"
FIXTURE_SECRETS = ["Fake-Pass-1234!", "AKIAIOSFODNN7EXAMPLE", "FakeUrlPass99"]
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5


class Settings:
    def __init__(self, log_level: str = "INFO"):
        self.log_level = log_level
        self.chroma_persist_dir = "chroma"

    def require(self, *groups):
        return None


def read_lines(log_dir: Path) -> list[dict]:
    path = log_dir / LOG_FILE
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]


def test_event_is_one_json_line_with_request_id(isolated_logs):
    setup_logging(Settings())
    with bind_request_id("req-123"):
        log_event("validation.result", passed=False, attempts=2)
    log_event("outside")

    inside, outside = read_lines(isolated_logs)
    assert inside["event"] == "validation.result"
    assert inside["level"] == "INFO"
    assert inside["request_id"] == "req-123"
    assert inside["passed"] is False and inside["attempts"] == 2
    assert inside["ts"].endswith("+00:00")
    assert outside["request_id"] is None


def test_request_id_field_used_outside_bind(isolated_logs):
    setup_logging(Settings())
    log_event("ui.pr_decision", request_id="req-456", decision="approve")
    with bind_request_id("req-bound"):
        log_event("inside", request_id="other")  # 묶은 구간의 요청 ID가 우선

    outside, inside = read_lines(isolated_logs)
    assert outside["request_id"] == "req-456" and outside["decision"] == "approve"
    assert inside["request_id"] == "req-bound"


def test_message_fields_and_exception_are_masked(isolated_logs):
    setup_logging(Settings())
    log_event(
        f"token={FAKE_TOKEN}",
        errors=[f"1:1: {FAKE_TOKEN}"],
        nested={"url": "https://u:FakeUrlPass99@h.example.com", "n": 3},
    )
    try:
        raise RuntimeError(f"실패 password=Fake-Pass-1234! {FAKE_TOKEN}")
    except RuntimeError:
        logging.getLogger("j2a.child").exception("child.error")

    text = (isolated_logs / LOG_FILE).read_text("utf-8")
    assert FAKE_TOKEN not in text
    assert "FakeUrlPass99" not in text
    assert "Fake-Pass-1234!" not in text
    first, second = read_lines(isolated_logs)
    assert first["nested"]["n"] == 3
    assert "***" in first["errors"][0]
    assert second["logger"] == "j2a.child"
    assert "RuntimeError" in second["exc"]


def test_setup_twice_does_not_duplicate(isolated_logs):
    setup_logging(Settings())
    setup_logging(Settings())
    log_event("once")
    assert [r["event"] for r in read_lines(isolated_logs)] == ["once"]


def test_log_level_filters_info(isolated_logs):
    setup_logging(Settings("WARNING"))
    log_event("info.event")
    log_event("warn.event", level=logging.WARNING)
    assert [r["event"] for r in read_lines(isolated_logs)] == ["warn.event"]


def test_console_output_is_masked(isolated_logs, capsys):
    setup_logging(Settings(), console=True)
    log_event("check", value=f"token={FAKE_TOKEN}")
    err = capsys.readouterr().err
    assert "check value=" in err
    assert FAKE_TOKEN not in err


@tool
def search_internal_guide(query: str) -> str:
    """가짜 가이드 검색."""
    return "가짜"


def test_convert_secret_fixture_leaves_no_secret_in_logs(isolated_logs, monkeypatch):
    """확인 조건 재현: Jenkinsfile.secret으로 convert 후 logs/에 비밀값이 없다."""
    import j2a.cli as cli

    data = {
        "workflow_yaml": "on: push\n",
        "citations": [],
        "todos": [],
        "unconverted": [],
        "secrets_to_register": ["NEXUS_DEPLOY_USERNAME", "NEXUS_DEPLOY_PASSWORD"],
    }
    model = fake_agent_model([AIMessage(content=json.dumps(data))] * 2)
    agent = build_converter(model=model, tools=[search_internal_guide])
    # 첫 검증은 원문 비밀값이 섞인 오류를 내서, 오류 로그에서도 가려지는지 본다
    queue = [[f"6:5: password = 'Fake-Pass-1234!' {FIXTURE_SECRETS[1]}"], []]
    monkeypatch.setattr(validator_mod, "validate_workflow", lambda y: queue.pop(0))
    monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
    monkeypatch.setattr(cli, "load_settings", lambda: Settings())
    monkeypatch.setattr(cli, "ensure_index_current", lambda persist_dir: None)
    monkeypatch.setattr(cli, "build_graph", lambda: build_graph(converter_agent=agent))

    result = CliRunner().invoke(app, ["convert", str(FIXTURE)])

    assert result.exit_code == 0, result.output
    text = "\n".join(p.read_text("utf-8") for p in isolated_logs.rglob("*") if p.is_file())
    for secret in FIXTURE_SECRETS:
        assert secret not in text
    events = [r["event"] for r in read_lines(isolated_logs)]
    for event in ("cli.convert", "request.start", "input.masked", "validation.result"):
        assert event in events
    assert events[-2:] == ["request.end", "history.saved"]  # 변환 기록은 요청이 끝난 뒤 저장
    records = read_lines(isolated_logs)
    req_ids = {r["request_id"] for r in records if r["event"] != "cli.convert"}
    assert len(req_ids) == 1 and None not in req_ids
    masked = next(r for r in records if r["event"] == "input.masked")
    assert masked["masked"] >= 3
    # credentialsId는 비밀값이 아니므로 모델 입력에 그대로 남는다
    sent = "\n".join(str(m.content) for m in model.seen[0])
    assert "nexus-deploy" in sent


def test_log_dir_constant_is_patched(isolated_logs):
    assert logging_setup.LOG_DIR == isolated_logs

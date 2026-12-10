import json
from pathlib import Path

import pytest
from fakes import fake_agent_model
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from typer.testing import CliRunner

from j2a.cli import app
from j2a.graph.agents.converter import build_converter
from j2a.graph.builder import build_graph
from j2a.graph.nodes import validator as validator_mod
from j2a.graph.nodes.report import build_convert_report
from j2a.graph.state import ConvertResult
from j2a.tools.guide_search import GuideIndexMissing

runner = CliRunner()


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "index" in result.output
    assert "convert" in result.output


@pytest.fixture
def fake_embeddings(monkeypatch):
    from langchain_core.embeddings import DeterministicFakeEmbedding

    import j2a.cli as cli

    monkeypatch.setattr(cli, "get_embeddings", lambda s: DeterministicFakeEmbedding(size=8))


def test_index_builds_and_reports(workspace, fake_embeddings):
    result = runner.invoke(app, ["index"])
    assert result.exit_code == 0, result.output
    assert "chunk 16개" in result.output
    assert "Action 18개" in result.output
    assert "추가 0개, 삭제 0개" in result.output
    assert (workspace / "chroma" / "manifest.json").is_file()


def test_index_lists_allowlist_changes(workspace, fake_embeddings):
    guide = workspace / "data" / "guide" / "jenkins-to-actions.md"
    text = guide.read_text(encoding="utf-8")
    guide.write_text(
        text.replace("| `actions/setup-go@v5` |", "| `actions/setup-go@v6` |", 1), encoding="utf-8"
    )
    result = runner.invoke(app, ["index"])
    assert result.exit_code == 0, result.output
    assert "+ actions/setup-go@v6" in result.output
    assert "- actions/setup-go@v5" in result.output
    assert "함께 커밋하세요" in result.output


def test_index_fails_on_broken_table(workspace, fake_embeddings):
    guide = workspace / "data" / "guide" / "jenkins-to-actions.md"
    text = guide.read_text(encoding="utf-8")
    guide.write_text(
        text.replace("| `actions/setup-go@v5` |", "| `actions/setup-go` |", 1), encoding="utf-8"
    )
    result = runner.invoke(app, ["index"])
    assert result.exit_code == 1
    assert "Action 표 오류" in result.output
    assert "data/guide/jenkins-to-actions.md:" in result.output


def test_index_fails_without_bedrock_keys(monkeypatch):
    import j2a.cli as cli
    from j2a.config import ConfigError

    def missing(_settings):
        raise ConfigError("필수 설정이 없습니다: BEDROCK_EMBEDDING_MODEL_ID")

    monkeypatch.setattr(cli, "get_embeddings", missing)
    result = runner.invoke(app, ["index"])
    assert result.exit_code == 1


# --- convert ---------------------------------------------------------------


FIXTURE = str(Path(__file__).parent / "fixtures" / "Jenkinsfile.min")
YML = "on: push\njobs:\n  build:\n    runs-on: [self-hosted, linux, x64, standard]\n"
ERR = "4:5: 오류 [syntax-check]"


def result_msg() -> AIMessage:
    data = {
        "workflow_yaml": YML,
        "citations": [],
        "todos": ["# TODO(j2a): retry(2) - 가이드에 매핑 없음"],
        "unconverted": [],
        "secrets_to_register": ["API_TOKEN"],
    }
    return AIMessage(content=json.dumps(data, ensure_ascii=False))


@tool
def search_internal_guide(query: str) -> str:
    """가짜 가이드 검색."""
    return "가짜"


@pytest.fixture(autouse=True)
def index_is_current(monkeypatch, request):
    """convert 테스트는 색인이 최신이라고 가정한다.

    해시 검사 자체는 `real_index_check` 마커를 붙인 테스트에서 시험한다.
    """
    if "real_index_check" in request.keywords:
        return
    import j2a.cli as cli

    monkeypatch.setattr(cli, "ensure_index_current", lambda persist_dir: None)


class OkSettings:
    log_level = "INFO"
    chroma_persist_dir = "chroma"

    def require(self, *groups):
        return None


@pytest.fixture
def fake_convert(monkeypatch):
    """가짜 모델과 가짜 검증으로 만든 그래프를 convert 명령에 넣는다."""
    import j2a.cli as cli

    def setup(validations):
        queue = list(validations)
        monkeypatch.setattr(validator_mod, "validate_workflow", lambda y: queue.pop(0))
        monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
        model = fake_agent_model([result_msg() for _ in validations])
        agent = build_converter(model=model, tools=[search_internal_guide])
        monkeypatch.setattr(cli, "load_settings", lambda: OkSettings())
        monkeypatch.setattr(cli, "build_graph", lambda: build_graph(converter_agent=agent))

    return setup


def test_convert_writes_output_and_report(fake_convert, tmp_path):
    fake_convert([[]])
    out = tmp_path / "sub" / "out.yml"

    result = runner.invoke(app, ["convert", FIXTURE, "-o", str(out)])

    assert result.exit_code == 0, result.output
    assert out.read_bytes() == YML.encode("utf-8")  # LF 그대로
    assert "시도 1회" in result.output
    assert "TODO(j2a): retry(2)" in result.output
    assert "API_TOKEN" in result.output


def test_convert_without_output_prints_yml(fake_convert):
    fake_convert([[ERR], []])

    result = runner.invoke(app, ["convert", FIXTURE])

    assert result.exit_code == 0, result.output
    assert YML.strip() in result.output
    assert "시도 2회" in result.output


def test_convert_fails_after_three_attempts(fake_convert, tmp_path):
    fake_convert([[ERR], [ERR], [ERR]])
    out = tmp_path / "out.yml"

    result = runner.invoke(app, ["convert", FIXTURE, "-o", str(out)])

    assert result.exit_code == 1
    assert not out.exists()
    assert "PR로 만들 수 없습니다" in result.output
    assert ERR in result.output


def test_convert_missing_input_file(tmp_path):
    result = runner.invoke(app, ["convert", str(tmp_path / "nope")])
    assert result.exit_code == 2


def test_convert_fails_without_settings(monkeypatch):
    import j2a.cli as cli
    from j2a.config import ConfigError

    class Missing:
        log_level = "INFO"
        chroma_persist_dir = "chroma"

        def require(self, *groups):
            raise ConfigError("필수 설정이 없습니다: ACTIONLINT_PATH")

    monkeypatch.setattr(cli, "load_settings", lambda: Missing())
    result = runner.invoke(app, ["convert", FIXTURE])
    assert result.exit_code == 1
    assert "ACTIONLINT_PATH" in result.output


def test_convert_without_index(monkeypatch):
    import j2a.cli as cli

    class NoIndexGraph:
        def invoke(self, state):
            raise GuideIndexMissing("가이드 색인이 없습니다.")

    monkeypatch.setattr(cli, "load_settings", lambda: OkSettings())
    monkeypatch.setattr(cli, "build_graph", lambda: NoIndexGraph())
    result = runner.invoke(app, ["convert", FIXTURE])
    assert result.exit_code == 1
    assert "j2a index" in result.output


def test_build_convert_report():
    result = ConvertResult(
        workflow_yaml=YML,
        citations=[],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    report = build_convert_report({"result": result, "attempts": 2})
    assert "actionlint 통과 (시도 3회)" in report
    assert "- 없음" in report
    assert "등록할 secret" not in report


# --- 해시 검사 (SERVICE.md 5.3절) -------------------------------------------


@pytest.mark.real_index_check
def test_convert_stops_when_guide_changed(workspace, fake_embeddings, monkeypatch):
    import j2a.cli as cli

    assert runner.invoke(app, ["index"]).exit_code == 0
    guide = workspace / "data" / "guide" / "jenkins-to-actions.md"
    guide.write_text(guide.read_text(encoding="utf-8") + "\n새 규칙\n", encoding="utf-8")

    def no_graph():
        raise AssertionError("해시가 다르면 그래프(LLM)를 만들지 않아야 한다")

    monkeypatch.setattr(cli, "build_graph", no_graph)
    result = runner.invoke(app, ["convert", FIXTURE])

    assert result.exit_code == 1
    assert "가이드가 변경되었습니다. `j2a index`를 실행하세요." in result.output


@pytest.mark.real_index_check
def test_convert_stops_without_index(workspace):
    result = runner.invoke(app, ["convert", FIXTURE])
    assert result.exit_code == 1
    assert "가이드 색인이 없습니다" in result.output


@pytest.mark.real_index_check
def test_convert_passes_check_after_index(workspace, fake_embeddings, monkeypatch):
    import j2a.cli as cli

    assert runner.invoke(app, ["index"]).exit_code == 0

    class Reached(Exception):
        pass

    def reached():
        raise Reached

    monkeypatch.setattr(cli, "build_graph", reached)
    settings = OkSettings()
    settings.chroma_persist_dir = str(workspace / "chroma")
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    result = runner.invoke(app, ["convert", FIXTURE])
    assert isinstance(result.exception, Reached)  # 해시 검사를 통과해 그래프까지 감

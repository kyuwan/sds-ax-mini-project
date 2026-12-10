"""변환 기록 저장 테스트."""

import json

from typer.testing import CliRunner

from j2a import history
from j2a.graph.state import Citation, ConvertResult

FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5


def state(request_id="req-0001", passed=True, token=""):
    result = ConvertResult(
        workflow_yaml=f"on: push\n# {token}\n",
        citations=[Citation(yaml_path="on", value="push", source="Jenkinsfile:1")],
        todos=[],
        unconverted=[],
        secrets_to_register=[],
    )
    return {
        "request_id": request_id,
        "jenkinsfile": f"pipeline {{}} // {token}",
        "shared_lib": None,
        "result": result,
        "validation_errors": [] if passed else ["오류"],
        "attempts": 0 if passed else 3,
    }


def test_record_is_masked_and_counts_attempts(tmp_path):
    record = history.build_record(state(token=FAKE_TOKEN), "Jenkinsfile", "cli")
    path = history.save_record(record, tmp_path)

    text = path.read_text(encoding="utf-8")
    assert FAKE_TOKEN not in text
    data = json.loads(text)
    assert data["passed"] is True and data["attempts"] == 1
    assert data["citations"] == [{"yaml_path": "on", "value": "push", "source": "Jenkinsfile:1"}]
    assert "# 변환 보고서" in data["report"]

    failed = history.build_record(state(passed=False), "Jenkinsfile", "ui")
    assert failed["passed"] is False and failed["attempts"] == 3


def test_keeps_only_latest_records(tmp_path):
    for i in range(5):
        record = history.build_record(state(request_id=f"req-{i:04d}"), "J", "ui")
        record["created_at"] = f"2026-12-10T00:00:0{i}+00:00"
        history.save_record(record, tmp_path, keep=3)

    records = history.list_records(tmp_path)
    assert [r["request_id"] for r in records] == ["req-0004", "req-0003", "req-0002"]


def test_default_limit_is_100():
    assert history.MAX_RECORDS == 100


def test_list_skips_broken_files(tmp_path):
    (tmp_path / "20261210T000000Z-broken.json").write_text("{", encoding="utf-8")
    assert history.list_records(tmp_path) == []
    assert history.list_records(tmp_path / "none") == []


def test_cli_convert_saves_record(monkeypatch, isolated_history, tmp_path):
    import j2a.cli as cli
    from j2a.cli import app

    class OkSettings:
        log_level = "INFO"
        chroma_persist_dir = "chroma"

        def require(self, *groups):
            return None

    monkeypatch.setattr(cli, "load_settings", lambda: OkSettings())
    monkeypatch.setattr(cli, "ensure_index_current", lambda persist_dir: None)
    monkeypatch.setattr(cli, "build_graph", lambda: None)
    monkeypatch.setattr(cli, "run_conversion", lambda *a, **k: state())
    jenkinsfile = tmp_path / "Jenkinsfile.min"
    jenkinsfile.write_text("pipeline {}", encoding="utf-8")

    result = CliRunner().invoke(app, ["convert", str(jenkinsfile)])

    assert result.exit_code == 0, result.output
    records = history.list_records(isolated_history)
    assert [(r["source_name"], r["via"]) for r in records] == [("Jenkinsfile.min", "cli")]

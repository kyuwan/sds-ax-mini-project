from typer.testing import CliRunner

from j2a.cli import app

runner = CliRunner()


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "index" in result.output
    assert "convert" in result.output


def test_unimplemented_command_fails():
    result = runner.invoke(app, ["convert"])
    assert result.exit_code == 1


def test_index_builds_and_reports(monkeypatch, tmp_path):
    from langchain_core.embeddings import DeterministicFakeEmbedding

    import j2a.cli as cli

    monkeypatch.setattr(cli, "get_embeddings", lambda s: DeterministicFakeEmbedding(size=8))
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    result = runner.invoke(app, ["index"])
    assert result.exit_code == 0, result.output
    assert "chunk 16개" in result.output


def test_index_fails_without_bedrock_keys(monkeypatch):
    import j2a.cli as cli
    from j2a.config import ConfigError

    def missing(_settings):
        raise ConfigError("필수 설정이 없습니다: BEDROCK_EMBEDDING_MODEL_ID")

    monkeypatch.setattr(cli, "get_embeddings", missing)
    result = runner.invoke(app, ["index"])
    assert result.exit_code == 1

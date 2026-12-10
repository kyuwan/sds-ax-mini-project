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

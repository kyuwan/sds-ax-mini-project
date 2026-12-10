"""j2a 명령줄 진입점."""

import typer

app = typer.Typer(help="Jenkins → GitHub Actions 전환 Agent", no_args_is_help=True)


def _not_implemented() -> None:
    typer.echo("아직 구현되지 않았습니다.", err=True)
    raise typer.Exit(code=1)


@app.command()
def index() -> None:
    """사내 가이드를 색인하고 Action allowlist를 만듭니다."""
    _not_implemented()


@app.command()
def convert() -> None:
    """Jenkinsfile을 GitHub Actions 워크플로로 변환합니다."""
    _not_implemented()

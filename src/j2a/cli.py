"""j2a 명령줄 진입점."""

import typer

from j2a.config import ConfigError, load_settings
from j2a.llm import get_embeddings
from j2a.rag.index import build_index, load_chunks

app = typer.Typer(help="Jenkins → GitHub Actions 전환 Agent", no_args_is_help=True)


def _not_implemented() -> None:
    typer.echo("아직 구현되지 않았습니다.", err=True)
    raise typer.Exit(code=1)


@app.command()
def index() -> None:
    """사내 가이드를 색인합니다."""
    settings = load_settings()
    try:
        embeddings = get_embeddings(settings)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    chunks = load_chunks()
    files = len({c.source for c in chunks})
    count = build_index(chunks, embeddings, settings.chroma_persist_dir)
    typer.echo(
        f"가이드 {files}개 파일, chunk {count}개를 색인했습니다 → {settings.chroma_persist_dir}/"
    )


@app.command()
def convert() -> None:
    """Jenkinsfile을 GitHub Actions 워크플로로 변환합니다."""
    _not_implemented()

"""j2a 명령줄 진입점."""

from pathlib import Path
from typing import Annotated

import typer

from j2a.config import ConfigError, load_settings
from j2a.graph.builder import build_graph, run_conversion
from j2a.graph.nodes.report import build_convert_report
from j2a.llm import get_embeddings
from j2a.logging_setup import log_event, setup_logging
from j2a.masking import mask
from j2a.rag.index import build_index, load_chunks
from j2a.tools.guide_search import GuideIndexMissing

app = typer.Typer(help="Jenkins → GitHub Actions 전환 Agent", no_args_is_help=True)


@app.command()
def index() -> None:
    """사내 가이드를 색인합니다."""
    settings = load_settings()
    setup_logging(settings)
    try:
        embeddings = get_embeddings(settings)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    chunks = load_chunks()
    files = len({c.source for c in chunks})
    count = build_index(chunks, embeddings, settings.chroma_persist_dir)
    log_event("index.built", files=files, chunks=count)
    typer.echo(
        f"가이드 {files}개 파일, chunk {count}개를 색인했습니다 → {settings.chroma_persist_dir}/"
    )


@app.command()
def convert(
    jenkinsfile: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Jenkinsfile 경로")
    ],
    output: Annotated[
        Path | None,
        typer.Option("-o", "--output", help="yml 저장 경로. 없으면 yml을 표준 출력으로 냅니다."),
    ] = None,
) -> None:
    """Jenkinsfile을 GitHub Actions 워크플로로 변환합니다.

    보고서는 표준 오류로 출력합니다. 3회 검증에 실패하면 yml을 저장하지 않고 종료 코드 1로 끝납니다.
    """
    settings = load_settings()
    setup_logging(settings)
    log_event("cli.convert", input=jenkinsfile.name, output=str(output) if output else None)
    try:
        settings.require("bedrock", "actionlint")
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    try:
        state = run_conversion(jenkinsfile.read_text(encoding="utf-8"), graph=build_graph())
    except GuideIndexMissing as exc:
        typer.echo(f"{exc} 먼저 `j2a index`를 실행하세요.", err=True)
        raise typer.Exit(code=1) from exc

    result = state.get("result")
    if state.get("validation_errors") or result is None:
        typer.echo(mask(state.get("answer") or "변환에 실패했습니다."), err=True)
        raise typer.Exit(code=1)

    yml = mask(result.workflow_yaml)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(yml, encoding="utf-8", newline="\n")
        typer.echo(f"yml을 저장했습니다 → {output}", err=True)
    else:
        typer.echo(yml)
    typer.echo(build_convert_report(state), err=True)

"""j2a 명령줄 진입점."""

from pathlib import Path
from typing import Annotated

import typer

from j2a.config import ConfigError, load_settings
from j2a.graph.builder import build_graph, run_conversion, run_request
from j2a.graph.nodes.guard import GuardError
from j2a.graph.nodes.report import build_report
from j2a.history import save_conversion
from j2a.llm import get_embeddings
from j2a.logging_setup import log_event, setup_logging
from j2a.masking import mask
from j2a.rag.allowlist import AllowlistError
from j2a.rag.index import run_index
from j2a.rag.lock import IndexBusy
from j2a.rag.manifest import IndexOutdated, ensure_index_current
from j2a.shared_lib import SharedLibError, load_shared_lib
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
    try:
        report = run_index(embeddings, settings.chroma_persist_dir)
    except AllowlistError as exc:
        log_event("index.failed", error=str(exc))
        typer.echo(mask(f"Action 표 오류로 색인하지 않았습니다: {exc}"), err=True)
        raise typer.Exit(code=1) from exc
    except IndexBusy as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    log_event(
        "index.built",
        files=report.files,
        chunks=report.chunks,
        actions=report.actions,
        added_uses=report.added_uses,
        removed_uses=report.removed_uses,
    )
    typer.echo(
        f"가이드 {report.files}개 파일, chunk {report.chunks}개, Action {report.actions}개를 "
        f"색인했습니다 → {settings.chroma_persist_dir}/"
    )
    typer.echo(
        f"allowlist 변경: 추가 {len(report.added_uses)}개, 삭제 {len(report.removed_uses)}개"
    )
    for uses in report.added_uses:
        typer.echo(f"  + {uses}")
    for uses in report.removed_uses:
        typer.echo(f"  - {uses}")
    if report.added_uses or report.removed_uses:
        typer.echo("가이드 md와 data/actions_allowlist.yaml을 함께 커밋하세요.")


@app.command()
def convert(
    jenkinsfile: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Jenkinsfile 경로")
    ],
    output: Annotated[
        Path | None,
        typer.Option("-o", "--output", help="yml 저장 경로. 없으면 yml을 표준 출력으로 냅니다."),
    ] = None,
    lib: Annotated[
        Path | None,
        typer.Option(
            "--lib",
            file_okay=False,
            help="Shared Library 디렉터리(vars/, src/ 구조). 없으면 SL 호출은 TODO로 남깁니다.",
        ),
    ] = None,
) -> None:
    """Jenkinsfile을 GitHub Actions 워크플로로 변환합니다.

    보고서는 표준 오류로 출력하고, `-o`를 주면 yml 옆에 `<이름>.report.md`로도 저장합니다.
    3회 검증에 실패하면 yml은 저장하지 않고 보고서만 남긴 뒤 종료 코드 1로 끝납니다.
    """
    settings = load_settings()
    setup_logging(settings)
    log_event(
        "cli.convert",
        input=jenkinsfile.name,
        output=str(output) if output else None,
        lib=str(lib) if lib else None,
    )
    shared_lib = None
    if lib is not None:
        try:
            shared_lib = load_shared_lib(lib)
        except SharedLibError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
    try:
        ensure_index_current(settings.chroma_persist_dir)
    except IndexOutdated as exc:
        log_event("index.outdated", error=str(exc))
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    try:
        settings.require("bedrock", "actionlint")
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    try:
        state = run_conversion(
            jenkinsfile.read_text(encoding="utf-8"), graph=build_graph(), shared_lib=shared_lib
        )
    except GuideIndexMissing as exc:
        typer.echo(f"{exc} 먼저 `j2a index`를 실행하세요.", err=True)
        raise typer.Exit(code=1) from exc
    save_conversion(state, jenkinsfile.name, "cli")

    report = build_report(state)
    report_path = report_path_for(output) if output is not None else None
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report + "\n", encoding="utf-8", newline="\n")

    result = state.get("result")
    if state.get("validation_errors") or result is None:
        typer.echo(report, err=True)
        if report_path is not None:
            typer.echo(f"보고서를 저장했습니다 → {report_path}", err=True)
        raise typer.Exit(code=1)

    yml = mask(result.workflow_yaml)
    if output is not None:
        output.write_text(yml, encoding="utf-8", newline="\n")
        typer.echo(f"yml을 저장했습니다 → {output}", err=True)
        typer.echo(f"보고서를 저장했습니다 → {report_path}", err=True)
    else:
        typer.echo(yml)
    typer.echo(report, err=True)


@app.command()
def ask(question: Annotated[str, typer.Argument(help="질문")]) -> None:
    """GitHub, Jenkins, 전환에 관한 질문에 출처를 붙여 답합니다.

    범위 밖 질문에는 거부 메시지로 답합니다. 거부와 안내도 정상 응답이라 종료 코드는 0입니다.
    """
    settings = load_settings()
    setup_logging(settings)
    log_event("cli.ask", question_chars=len(question))
    if not question.strip():
        typer.echo("질문을 입력하세요.", err=True)
        raise typer.Exit(code=1)
    try:
        ensure_index_current(settings.chroma_persist_dir)
    except IndexOutdated as exc:
        log_event("index.outdated", error=str(exc))
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    try:
        settings.require("bedrock")
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    try:
        state = run_request(question, graph=build_graph())
    except GuideIndexMissing as exc:
        typer.echo(f"{exc} 먼저 `j2a index`를 실행하세요.", err=True)
        raise typer.Exit(code=1) from exc
    except GuardError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(mask(state.get("answer") or "답변이 없습니다."))


def report_path_for(output: Path) -> Path:
    """yml 저장 경로 옆의 보고서 경로. 예: ci.yml → ci.report.md"""
    return output.with_name(f"{output.stem}.report.md")

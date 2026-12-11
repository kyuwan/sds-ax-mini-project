"""j2a 명령줄 진입점."""

import getpass
import os
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Annotated

import typer

from j2a.config import ConfigError, load_settings
from j2a.graph.builder import (
    build_graph,
    list_pending,
    load_pending,
    resume_pr,
    review_view,
    run_conversion,
    run_pr,
    run_request,
)
from j2a.graph.checkpoint import open_checkpointer
from j2a.graph.nodes.guard import GuardError, normalize_repo
from j2a.graph.nodes.human_review import (
    DEFAULT_BASE,
    approve_decision,
    edit_decision,
    reject_decision,
)
from j2a.graph.nodes.report import build_report
from j2a.history import save_conversion
from j2a.llm import get_embeddings
from j2a.logging_setup import log_event, setup_logging
from j2a.masking import mask
from j2a.naming import InvalidName, normalize_name
from j2a.rag.allowlist import AllowlistError
from j2a.rag.index import EmbeddingFailed, run_index
from j2a.rag.lock import IndexBusy
from j2a.rag.manifest import IndexOutdated, ensure_index_current
from j2a.shared_lib import SharedLibError, load_shared_lib
from j2a.tools.github_mcp import check_tool_names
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
    except EmbeddingFailed as exc:
        log_event("index.failed", error=str(exc))
        typer.echo(f"{exc}\n기존 색인은 그대로입니다.", err=True)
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


# --- j2a pr ------------------------------------------------------------------

RULE = "─" * 60


def edit_text(text: str, suffix: str) -> str | None:
    """임시 파일을 에디터(`VISUAL`/`EDITOR`, 없으면 Windows는 notepad, 그 밖은 vi)로 연다.

    에디터를 닫으면 고친 내용을, 바뀐 것이 없으면 None을 돌려준다. 임시 파일은 지운다.
    """
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if not editor:
        editor = "notepad" if os.name == "nt" else "vi"
    fd, name = tempfile.mkstemp(prefix="j2a-", suffix=suffix)
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        subprocess.run([*shlex.split(editor, posix=os.name != "nt"), str(path)], check=True)
        edited = path.read_text(encoding="utf-8")
    finally:
        path.unlink(missing_ok=True)
    return None if edited == text else edited


def show_review(view: dict) -> None:
    """승인 화면을 출력한다 (SERVICE.md 3.2절). 화면 데이터는 이미 마스킹되어 있다."""
    out = []
    out.append(f"{RULE}\n승인 화면 · 요청 ID {view['request_id']}\n{RULE}")
    out.append(f"저장소   {view['repo']}  (base: {view['base']})")
    out.append(f"브랜치   {view['branch']}")
    warning = "   ⚠ 기존 파일을 덮어씁니다" if view["overwrite"] else ""
    out.append(f"파일     {view['path']}{warning}")
    out.append(f"PR 제목  {view['title']}")
    out.append(f"\n[yml]\n{view['yaml'].rstrip()}")
    if view["report"] not in view["body"]:
        out.append(f"\n[변환 보고서]\n{view['report']}")
    out.append(f"\n[PR 본문]\n{view['body']}")
    if view["edit_errors"]:
        out.append("\n[수정 검증 실패] 고친 yml을 다시 고쳐야 승인할 수 있습니다.")
        out += [f"  - {e}" for e in view["edit_errors"]]
    if view["notice"]:
        out.append(f"\n[안내] {view['notice']}")
    typer.echo(mask("\n".join(out)))


def ask_decision(view: dict, reviewer: str) -> dict | None:
    """사람의 결정을 입력받는다. None이면 아무것도 넣지 않고 화면을 다시 보여 준다."""
    choice = ""
    while choice not in ("a", "e", "r"):
        choice = typer.prompt("[a]승인 / [e]수정 / [r]거부").strip().lower()
    if choice == "r":
        if not typer.confirm("PR을 만들지 않고 끝낼까요?", default=False):
            return None
        return reject_decision(reviewer)
    if choice == "a":
        confirmed = False
        if view["overwrite"]:
            if not typer.confirm(f"{view['path']}의 기존 파일을 덮어씁니다. 계속할까요?"):
                return None
            confirmed = True
        return approve_decision(view, reviewer, confirm_overwrite=confirmed)

    what = ""
    while what not in ("1", "2", "3", "4"):
        what = typer.prompt("고칠 것: [1]yml(에디터) [2]PR 제목 [3]PR 본문(에디터) [4]이름").strip()
    if what == "1":
        text = edit_text(view["yaml"], ".yml")
        if text is None:
            typer.echo("yml을 바꾸지 않았습니다.")
            return None
        return edit_decision(reviewer, yaml=text)
    if what == "2":
        return edit_decision(reviewer, title=typer.prompt("PR 제목", default=view["title"]))
    if what == "3":
        text = edit_text(view["body"], ".md")
        if text is None:
            typer.echo("본문을 바꾸지 않았습니다.")
            return None
        return edit_decision(reviewer, body=text)
    return edit_decision(reviewer, name=typer.prompt("워크플로 이름 (영문 소문자·숫자·-)"))


def review_loop(graph, state: dict, reviewer: str) -> dict:
    """승인 화면에서 멈춰 있는 동안 화면을 보여 주고 결정을 넣는다. 자동 승인은 없다."""
    while (view := review_view(state)) is not None:
        show_review(view)
        decision = ask_decision(view, reviewer)
        if decision is not None:
            state = resume_pr(state["request_id"], decision, graph)
    return state


def save_outputs(state: dict, output: Path) -> None:
    """`-o`로 받은 경로에 yml과 보고서를 쓴다 (거부해도 로컬에 남긴다)."""
    report_path = report_path_for(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_report(state) + "\n", encoding="utf-8", newline="\n")
    result = state.get("result")
    if result is not None:
        output.write_text(mask(result.workflow_yaml), encoding="utf-8", newline="\n")
        typer.echo(f"yml을 저장했습니다 → {output}", err=True)
    typer.echo(f"보고서를 저장했습니다 → {report_path}", err=True)


@app.command()
def pr(
    jenkinsfile: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Jenkinsfile 경로")
    ],
    repo: Annotated[str, typer.Option("--repo", help="PR을 만들 저장소 (owner/repo)")],
    base: Annotated[str, typer.Option("--base", help="PR base 브랜치")] = DEFAULT_BASE,
    name: Annotated[
        str | None, typer.Option("--name", help="워크플로 이름 (기본 ci, 영문 소문자·숫자·-)")
    ] = None,
    lib: Annotated[
        Path | None,
        typer.Option("--lib", file_okay=False, help="Shared Library 디렉터리(vars/, src/ 구조)"),
    ] = None,
    reviewer: Annotated[
        str | None, typer.Option("--reviewer", help="결정자 이름 (기본: OS 사용자 이름)")
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("-o", "--output", help="yml 저장 경로. 보고서는 옆에 <이름>.report.md로"),
    ] = None,
) -> None:
    """Jenkinsfile을 변환하고, 사람의 승인을 받아 PR을 만듭니다.

    승인 화면에서 a(승인), e(수정), r(거부)를 고릅니다. 승인 전에는 GitHub에 쓰지 않습니다.
    도중에 끝내면(Ctrl+C) 승인 대기로 남고 `j2a resume <요청 ID>`로 이어 갈 수 있습니다.
    PR을 만들었거나 거부했으면 종료 코드 0, 변환·확인·PR 생성에 실패하면 1입니다.
    """
    settings = load_settings()
    setup_logging(settings)
    log_event("cli.pr", input=jenkinsfile.name, lib=str(lib) if lib else None)
    repo_name = normalize_repo(repo)
    if repo_name is None:
        typer.echo(f"저장소는 owner/repo 형식이어야 합니다: {repo}", err=True)
        raise typer.Exit(code=1)
    try:
        normalize_name(name)
    except InvalidName as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    shared_lib = None
    if lib is not None:
        try:
            shared_lib = load_shared_lib(lib)
        except SharedLibError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
    check_pr_ready(settings)
    reviewer = (reviewer or getpass.getuser()).strip()

    with open_checkpointer(settings.checkpoint_db) as saver:
        graph = build_graph(checkpointer=saver)
        state: dict = {}
        try:
            state = run_pr(
                jenkinsfile.read_text(encoding="utf-8"),
                repo_name,
                graph,
                base=base,
                name=name,
                shared_lib=shared_lib,
            )
            state = review_loop(graph, state, reviewer)
        except GuideIndexMissing as exc:
            typer.echo(f"{exc} 먼저 `j2a index`를 실행하세요.", err=True)
            raise typer.Exit(code=1) from exc
        except (typer.Abort, KeyboardInterrupt) as exc:
            leave_waiting(state)
            raise typer.Exit(code=1) from exc
    finish_pr(state, jenkinsfile.name, output)


def check_pr_ready(settings) -> None:
    """`j2a pr`·`j2a resume` 공통 사전 검사: 색인 해시, 필수 설정, GitHub tool 목록."""
    try:
        ensure_index_current(settings.chroma_persist_dir)
    except IndexOutdated as exc:
        log_event("index.outdated", error=str(exc))
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    try:
        settings.require("bedrock", "actionlint", "github")
        check_tool_names(settings.github_tools)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc


def leave_waiting(state: dict) -> None:
    """승인 화면에서 끝냈을 때 이어 가는 방법을 알린다."""
    request_id = state.get("request_id")
    if request_id and review_view(state) is not None:
        log_event("review.left_waiting")
        typer.echo(
            f"\n승인 대기로 남겨 둡니다. `j2a resume {request_id}`로 이어 갈 수 있습니다.",
            err=True,
        )


def finish_pr(state: dict, source_name: str, output: Path | None) -> None:
    """PR 요청을 마무리한다: 기록 저장, `-o` 저장, 결과 출력과 종료 코드."""
    save_conversion(state, source_name, "cli")
    if output is not None and state.get("result") is not None:
        save_outputs(state, output)
    status = state.get("pr_status")
    if status in ("created", "rejected"):
        typer.echo(mask(state.get("answer") or ""))
        return
    if status == "failed":
        typer.echo(mask(state.get("answer") or "PR 요청이 실패했습니다."), err=True)
    else:
        typer.echo(build_report(state), err=True)
    raise typer.Exit(code=1)


def show_pending(pending) -> None:
    """승인 대기 목록을 출력한다 (요청 ID, 저장소, 요청 시각, 브랜치)."""
    if not pending:
        typer.echo("승인 대기 요청이 없습니다.")
        return
    typer.echo(f"승인 대기 {len(pending)}건 (최신순)")
    for p in pending:
        when = p.requested_at[:19].replace("T", " ")
        typer.echo(f"  {p.request_id}  {p.repo}  {when} UTC  {p.branch or ''}")
    typer.echo("이어 가려면: j2a resume <요청 ID>")


@app.command()
def resume(
    request_id: Annotated[
        str | None, typer.Argument(help="이어 갈 요청 ID. 비우면 승인 대기 목록을 보여 줍니다.")
    ] = None,
    reviewer: Annotated[
        str | None, typer.Option("--reviewer", help="결정자 이름 (기본: OS 사용자 이름)")
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("-o", "--output", help="yml 저장 경로. 보고서는 옆에 <이름>.report.md로"),
    ] = None,
) -> None:
    """승인 대기 중인 PR 요청을 이어 갑니다. 요청 ID를 비우면 대기 목록을 보여 줍니다.

    승인 화면에서 a(승인), e(수정), r(거부)를 고릅니다. 종료 코드는 `j2a pr`과 같습니다.
    """
    settings = load_settings()
    setup_logging(settings)
    log_event("cli.resume", request_id=request_id)
    check_pr_ready(settings)
    reviewer = (reviewer or getpass.getuser()).strip()

    with open_checkpointer(settings.checkpoint_db) as saver:
        graph = build_graph(checkpointer=saver)
        if request_id is None:
            show_pending(list_pending(graph))
            return
        state = load_pending(request_id.strip(), graph)
        if state is None:
            typer.echo(
                f"승인 대기 중인 요청이 아닙니다: {mask(request_id)}. "
                "`j2a resume`으로 대기 목록을 확인하세요.",
                err=True,
            )
            raise typer.Exit(code=1)
        try:
            state = review_loop(graph, state, reviewer)
        except (typer.Abort, KeyboardInterrupt) as exc:
            leave_waiting(state)
            raise typer.Exit(code=1) from exc
    finish_pr(state, f"resume {request_id.strip()[:8]}", output)


EVAL_RESULTS_DIR = Path("eval/results")


def _save_eval_result(prefix: str, data: dict) -> Path:
    """평가 결과를 `eval/results/<prefix>-<UTC 시각>.json`에 마스킹해서 저장한다."""
    import json
    from datetime import UTC, datetime

    EVAL_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = EVAL_RESULTS_DIR / f"{prefix}-{stamp}.json"
    path.write_text(mask(json.dumps(data, ensure_ascii=False, indent=2)), encoding="utf-8")
    return path


@app.command("eval")
def eval_(
    rag: Annotated[
        bool, typer.Option("--rag", help="RAG recall@3만 측정합니다 (eval/rag_samples.json)")
    ] = False,
    types: Annotated[
        list[str] | None, typer.Option("--type", help="이 유형만 평가합니다 (여러 번 지정 가능)")
    ] = None,
    ids: Annotated[
        list[str] | None, typer.Option("--id", help="이 케이스만 평가합니다 (여러 번 지정 가능)")
    ] = None,
    runs: Annotated[
        int, typer.Option("--runs", min=1, max=3, help="케이스당 최대 실행 횟수 (기본 3)")
    ] = 3,
) -> None:
    """평가를 실행합니다 (SERVICE.md 8절). `--rag`는 가이드 검색 recall@3을 잽니다 (5.2절)."""
    settings = load_settings()
    setup_logging(settings)
    if rag:
        _eval_rag(settings)
    else:
        _eval_cases(settings, types or [], ids or [], runs)


def _eval_cases(settings, types: list[str], ids: list[str], runs: int) -> None:
    import math

    from j2a.evaluation.judges import REQUIRES, build_judges
    from j2a.evaluation.runner import EvalSetError, load_cases, run_eval, select_cases
    from j2a.logging_setup import LOG_DIR

    try:
        cases = select_cases(load_cases(), types, ids)
        unsupported = sorted({c["type"] for c in cases} - set(REQUIRES))
        if unsupported:
            raise EvalSetError(f"아직 판정하지 않는 유형: {unsupported}. --type으로 빼세요.")
        ensure_index_current(settings.chroma_persist_dir)
        for t in {c["type"] for c in cases}:
            settings.require(*REQUIRES[t])
    except (EvalSetError, IndexOutdated, ConfigError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    need = math.ceil(runs * 2 / 3)
    typer.echo(f"케이스 {len(cases)}개, 케이스당 최대 {runs}회 실행, {need}회 이상 통과하면 성공")

    def on_case(r) -> None:
        mark = "통과" if r.passed else "실패"
        typer.echo(f"{mark} {r.id} ({r.type}) {r.run_passes}/{len(r.runs)}")
        for i, o in enumerate(r.runs, 1):
            for reason in o.reasons:
                typer.echo(mask(f"    {i}회: {reason}"))

    judges = build_judges({c["type"] for c in cases}, LOG_DIR, load_cases())
    report = run_eval(cases, judges, runs=runs, need=need, on_case=on_case)
    path = _save_eval_result("eval", report.to_dict())
    log_event("eval.done", by_type=report.by_type())
    typer.echo("")
    typer.echo(report.table())
    typer.echo(f"저장: {path}")


def _eval_rag(settings) -> None:
    from j2a.evaluation.rag import RagSamplesError, load_rag_samples, measure_recall
    from j2a.rag.index import open_index
    from j2a.tools.guide_search import search_guide

    try:
        ensure_index_current(settings.chroma_persist_dir)
        settings.require("bedrock")
        samples, threshold = load_rag_samples()
    except (IndexOutdated, ConfigError, RagSamplesError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    store = open_index(get_embeddings(settings), settings.chroma_persist_dir)
    try:
        report = measure_recall(samples, lambda q: search_guide(q, store), threshold)
    except GuideIndexMissing as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    path = _save_eval_result("rag", report.to_dict())
    log_event("eval.rag", recall=report.recall, hits=report.hits, total=len(report.cases))
    verdict = "통과" if report.passed else "미달"
    typer.echo(
        f"RAG recall@{report.k}: {report.recall:.2f} ({report.hits}/{len(report.cases)}) "
        f"기준 {report.threshold} → {verdict}"
    )
    for c in report.missed:
        typer.echo(
            mask(
                f"  놓침 {c.id}: {c.question} | 기대 {','.join(c.expected)} "
                f"| 검색 {','.join(c.found)}"
            )
        )
    typer.echo(f"저장: {path}")
    if not report.passed:
        raise typer.Exit(code=1)

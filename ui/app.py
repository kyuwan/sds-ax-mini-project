"""j2a 웹 UI (SERVICE.md 3.5절). 실행: `uv run streamlit run ui/app.py`

CLI와 같은 함수(`run_conversion`, `build_report` 등)를 부른다. 변환·질의응답 로직을 여기에 따로
만들지 않고, 화면 배치만 한다. 화면에 내보내는 텍스트는 모두 `mask()`를 거친다.
"""

import html

import streamlit as st

from j2a.config import ConfigError, load_settings
from j2a.graph.agents.qa import NO_SOURCES, group_sources
from j2a.graph.builder import build_graph, run_conversion, run_request
from j2a.graph.nodes.guard import GuardError
from j2a.graph.nodes.report import build_report
from j2a.llm import get_embeddings
from j2a.logging_setup import log_event, setup_logging
from j2a.masking import mask
from j2a.rag.allowlist import AllowlistError
from j2a.rag.index import run_index
from j2a.rag.lock import IndexBusy, index_running
from j2a.rag.manifest import IndexOutdated, ensure_index_current
from j2a.shared_lib import SharedLibError, load_shared_lib_zip
from j2a.tools.guide_search import GuideIndexMissing
from j2a.yaml_lines import annotate

DEFAULT_NAME = "ci"
YAML_TABLE_CSS = """
<style>
.j2a-yml { border-collapse: collapse; width: 100%; font-family: ui-monospace, monospace;
  font-size: 0.82rem; }
.j2a-yml td { padding: 0 0.5rem; vertical-align: top; border: none; }
.j2a-yml td.no { color: #999; text-align: right; user-select: none; width: 2.5rem; }
.j2a-yml td.code { white-space: pre; }
.j2a-yml td.src { color: #1a7f37; white-space: nowrap; font-size: 0.75rem; }
.j2a-yml tr:hover { background: rgba(127, 127, 127, 0.12); }
</style>
"""


class StopRequest(Exception):
    """화면에 안내만 띄우고 요청을 멈출 때."""


def prepare(settings, *groups: str) -> None:
    """CLI 명령과 같은 사전 검사: 색인 해시 확인과 필수 설정. 색인 중이면 멈춘다."""
    if index_running(settings.chroma_persist_dir):
        raise StopRequest("가이드를 색인하는 중입니다. 끝난 뒤 다시 시도하세요.")
    try:
        ensure_index_current(settings.chroma_persist_dir)
    except IndexOutdated as exc:
        log_event("index.outdated", error=str(exc))
        raise StopRequest(str(exc)) from exc
    try:
        settings.require(*groups)
    except ConfigError as exc:
        raise StopRequest(str(exc)) from exc


# --- 변환 탭 ---------------------------------------------------------------


def run_convert(settings, jenkinsfile: str, lib_zip: bytes | None) -> dict:
    """`j2a convert`와 같은 흐름으로 변환하고, 화면에 쓸 값(모두 마스킹)을 돌려준다."""
    shared_lib = load_shared_lib_zip(lib_zip) if lib_zip is not None else None
    prepare(settings, "bedrock", "actionlint")
    try:
        state = run_conversion(jenkinsfile, graph=build_graph(), shared_lib=shared_lib)
    except GuideIndexMissing as exc:
        raise StopRequest(f"{exc} 먼저 `j2a index`를 실행하세요.") from exc
    result = state.get("result")
    passed = not state.get("validation_errors") and result is not None
    return {
        "jenkinsfile": mask(state.get("jenkinsfile") or jenkinsfile),
        "yaml": mask(result.workflow_yaml) if result is not None else None,
        "citations": list(result.citations) if result is not None else [],
        "report": build_report(state),
        "passed": passed,
    }


def yaml_table(yml: str, citations) -> tuple[str, list]:
    """yml 줄마다 출처를 붙인 HTML 표. (HTML, 줄을 찾지 못한 인용)."""
    rows, unplaced = annotate(yml, citations)
    body = "".join(
        "<tr>"
        f'<td class="no">{row.number}</td>'
        f'<td class="code">{html.escape(mask(row.text)) or "&nbsp;"}</td>'
        f'<td class="src">{"<br>".join(html.escape(mask(s)) for s in row.sources)}</td>'
        "</tr>"
        for row in rows
    )
    return f'{YAML_TABLE_CSS}<table class="j2a-yml">{body}</table>', unplaced


def show_convert_result(out: dict) -> None:
    if out["passed"]:
        st.success("변환과 검증(actionlint·인용 검사)을 통과했습니다.")
    else:
        st.error("검증을 3회 시도했지만 통과하지 못했습니다. 이 결과는 PR로 만들 수 없습니다.")

    left, right = st.columns(2)
    with left:
        st.subheader("원본 Jenkinsfile")
        st.code(out["jenkinsfile"], language="groovy", line_numbers=True)
    with right:
        st.subheader("워크플로 yml" if out["passed"] else "마지막 yml (검증 실패)")
        if out["yaml"] is None:
            st.info("yml이 없습니다.")
        else:
            st.caption("오른쪽 초록색 글자는 그 줄의 근거(`파일:줄`)입니다.")
            table, unplaced = yaml_table(out["yaml"], out["citations"])
            st.html(table)
            if unplaced:
                st.caption("줄을 찾지 못한 인용")
                st.markdown(
                    "\n".join(f"- `{mask(c.yaml_path)}` → `{mask(c.source)}`" for c in unplaced)
                )

    name = out.get("name") or DEFAULT_NAME
    col_yml, col_report, _ = st.columns([1, 1, 3])
    with col_yml:
        st.download_button(
            "yml 다운로드",
            data=out["yaml"] or "",
            file_name=f"{name}.yml",
            mime="text/yaml",
            disabled=not out["passed"],
        )
    with col_report:
        st.download_button(
            "보고서 다운로드",
            data=out["report"] + "\n",
            file_name=f"{name}.report.md",
            mime="text/markdown",
        )
    st.divider()
    st.markdown(out["report"])


def convert_tab(settings) -> None:
    st.markdown(
        "Jenkinsfile을 올리거나 붙여 넣으면 GitHub Actions 워크플로로 바꾸고, "
        "yml 줄마다 근거를 표시합니다."
    )
    uploaded = st.file_uploader("Jenkinsfile 업로드", key="jenkinsfile_upload")
    pasted = st.text_area("또는 붙여 넣기", height=200, key="jenkinsfile_text")
    lib = st.file_uploader(
        "Shared Library (선택): vars/·src/ 구조를 그대로 묶은 zip",
        type=["zip"],
        key="lib_upload",
    )
    if st.button("변환", type="primary", key="convert_button"):
        text = uploaded.getvalue().decode("utf-8") if uploaded is not None else pasted
        if not text.strip():
            st.warning("Jenkinsfile을 올리거나 붙여 넣으세요.")
        else:
            log_event("ui.convert", chars=len(text), lib=lib is not None)
            try:
                with st.spinner("변환하고 검증하는 중입니다… (1~2분 걸릴 수 있습니다)"):
                    out = run_convert(
                        settings, text.replace("\r\n", "\n"), lib.getvalue() if lib else None
                    )
                st.session_state["convert"] = out
            except (StopRequest, SharedLibError) as exc:
                st.session_state.pop("convert", None)
                st.error(mask(str(exc)))
    if "convert" in st.session_state:
        show_convert_result(st.session_state["convert"])


# --- 질문하기 탭 -------------------------------------------------------------


def run_ask(settings, question: str) -> dict:
    """`j2a ask`와 같은 흐름으로 답하고, 화면에 쓸 채팅 메시지(모두 마스킹)를 돌려준다.

    kind: answer(출처 있는 답변), refuse(범위 밖 거부), notice(안내), error(실패)
    """
    prepare(settings, "bedrock")
    try:
        state = run_request(question, graph=build_graph())
    except GuideIndexMissing as exc:
        raise StopRequest(f"{exc} 먼저 `j2a index`를 실행하세요.") from exc
    except GuardError as exc:
        raise StopRequest(str(exc)) from exc
    qa = state.get("qa_result")
    if qa is not None:
        return {
            "role": "assistant",
            "kind": "answer",
            "content": mask(qa.answer.strip()),
            "sources": [mask(line) for line in group_sources(qa.sources)],
        }
    kind = "refuse" if state.get("intent") == "refuse" else "notice"
    content = mask(state.get("answer") or "답변이 없습니다.")
    return {"role": "assistant", "kind": kind, "content": content, "sources": []}


def show_message(message: dict) -> None:
    with st.chat_message(message["role"]):
        kind = message.get("kind")
        if kind == "refuse":
            st.warning(message["content"])
        elif kind == "error":
            st.error(message["content"])
        else:
            st.markdown(message["content"])
        if message.get("sources"):
            st.caption("출처")
            st.markdown("\n".join(f"- `{s}`" for s in message["sources"]))
        elif kind == "answer":
            st.caption(NO_SOURCES)


def ask_tab(settings) -> None:
    st.markdown(
        "GitHub, Jenkins, GitHub Actions 전환에 관해 물어보세요. "
        "사내 가이드를 먼저 찾고, 부족하면 GitHub 공식 문서를 찾아 출처와 함께 답합니다."
    )
    chat = st.session_state.setdefault("chat", [])
    history = st.container()
    question = st.chat_input("질문을 입력하세요", key="ask_input")
    if question and question.strip():
        log_event("ui.ask", question_chars=len(question))
        chat.append({"role": "user", "kind": "question", "content": mask(question)})
        try:
            with st.spinner("답변을 찾는 중입니다…"):
                chat.append(run_ask(settings, question))
        except StopRequest as exc:
            chat.append({"role": "assistant", "kind": "error", "content": mask(str(exc))})
    with history:
        for message in chat:
            show_message(message)


# --- 다시 색인 (T29a) ---------------------------------------------------------


def reindex(settings) -> None:
    """`j2a index`와 같은 `run_index()`를 부른다. 결과는 다음 화면에 보이도록 세션에 둔다."""
    log_event("ui.reindex")
    try:
        with st.spinner("가이드를 색인하는 중입니다…"):
            report = run_index(get_embeddings(settings), settings.chroma_persist_dir)
    except AllowlistError as exc:
        log_event("index.failed", error=str(exc))
        st.error(
            mask(f"Action 표 오류로 색인하지 않았습니다. 기존 allowlist는 그대로입니다.\n\n{exc}")
        )
        return
    except (IndexBusy, ConfigError) as exc:
        st.error(mask(str(exc)))
        return
    log_event(
        "index.built",
        files=report.files,
        chunks=report.chunks,
        actions=report.actions,
        added_uses=report.added_uses,
        removed_uses=report.removed_uses,
    )
    st.session_state["index_report"] = report
    st.rerun()


def show_index_report(report) -> None:
    lines = [
        f"가이드 {report.files}개 파일, chunk {report.chunks}개, "
        f"Action {report.actions}개를 색인했습니다.",
        "",
        f"allowlist 변경: 추가 {len(report.added_uses)}개, 삭제 {len(report.removed_uses)}개",
    ]
    lines += [f"- 추가 `{u}`" for u in report.added_uses]
    lines += [f"- 삭제 `{u}`" for u in report.removed_uses]
    st.success(mask("\n".join(lines)))
    st.info(
        "가이드 md와 `data/actions_allowlist.yaml`은 자동으로 커밋되지 않습니다. "
        "확인한 뒤 직접 커밋하세요."
    )


def index_gate(settings) -> bool:
    """색인이 최신이면 True. 색인 중이거나 해시가 다르면 탭 대신 안내(와 버튼)를 띄운다."""
    persist_dir = settings.chroma_persist_dir
    if index_running(persist_dir):
        st.info("가이드를 색인하는 중입니다. 끝나면 새로 고침하세요. 그동안 변환·질문은 막습니다.")
        st.button("새로 고침", key="refresh_button")
        return False
    try:
        ensure_index_current(persist_dir)
    except IndexOutdated as exc:
        log_event("index.outdated", error=str(exc))
        st.warning(mask(str(exc)))
        st.markdown(
            "가이드가 바뀌면 인용 검사가 틀어지므로, 다시 색인할 때까지 모든 탭을 막습니다."
        )
        if st.button("다시 색인", type="primary", key="reindex_button"):
            reindex(settings)
        return False
    if report := st.session_state.pop("index_report", None):
        show_index_report(report)
    return True


# --- 화면 조립 ---------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Jenkins → GitHub Actions 전환", layout="wide")
    settings = load_settings()
    setup_logging(settings)
    st.title("Jenkins → GitHub Actions 전환")
    if not index_gate(settings):
        st.stop()
    tab_convert, tab_ask = st.tabs(["변환", "질문하기"])
    with tab_convert:
        convert_tab(settings)
    with tab_ask:
        ask_tab(settings)


main()

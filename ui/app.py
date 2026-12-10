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
from j2a.graph.state import Citation
from j2a.history import MAX_RECORDS, list_records, save_conversion
from j2a.llm import get_embeddings
from j2a.logging_setup import log_event, setup_logging
from j2a.masking import mask
from j2a.rag.allowlist import AllowlistError
from j2a.rag.index import run_index
from j2a.rag.lock import IndexBusy, index_running
from j2a.rag.manifest import IndexOutdated, ensure_index_current, read_manifest
from j2a.shared_lib import SharedLibError, load_shared_lib_zip
from j2a.tools.guide_search import GuideIndexMissing
from j2a.yaml_lines import annotate

DEFAULT_NAME = "ci"
PASTE = "붙여넣기"
UPLOAD = "업로드"
YAML_TABLE_CSS = """
<style>
.j2a-yml-wrap { background: #fff; border: 1px solid #D5DBE4; border-radius: 4px;
  padding: 0.5rem 0; overflow-x: auto; }
/* 근거 칸이 긴 yml 줄에 밀려 화면 밖으로 나가지 않게 칸 너비를 고정하고 코드는 줄바꿈한다 */
.j2a-yml { border-collapse: collapse; width: 100%; table-layout: fixed;
  font-family: ui-monospace, monospace; font-size: 0.82rem; }
.j2a-yml th { position: sticky; top: 0; background: #F4F6FA; color: #5B6575; font-weight: 600;
  font-size: 0.75rem; text-align: left; padding: 0.25rem 0.6rem;
  border-bottom: 1px solid #D5DBE4; }
.j2a-yml th.no, .j2a-yml td.no { width: 2.8rem; text-align: right; }
.j2a-yml th.src, .j2a-yml td.src { width: 15rem; }
.j2a-yml td { padding: 0.05rem 0.6rem; vertical-align: top; border: none; }
.j2a-yml td.no { color: #98A2B3; user-select: none; border-right: 1px solid #E4E8EF; }
.j2a-yml td.code { white-space: pre-wrap; overflow-wrap: anywhere; color: #1C2430; }
.j2a-yml td.src { border-left: 1px solid #E4E8EF; font-size: 0.72rem; line-height: 1.5; }
.j2a-yml .cite { display: inline-block; color: #1A7F37; background: #E9F6EC;
  border: 1px solid #B7E1C1; border-radius: 3px; padding: 0 0.3rem;
  margin: 0.05rem 0.2rem 0.05rem 0;
  overflow-wrap: anywhere; }
.j2a-yml tr:hover td { background: #EEF3FB; }
</style>
"""
HEADER_CSS = """
<style>
/* Streamlit 기본 상단 바와 본문 위 여백을 없애 헤더를 화면 맨 위에 붙인다 */
[data-testid="stHeader"] { display: none; }
[data-testid="stMainBlockContainer"], .block-container { padding-top: 0.6rem !important; }
.j2a-header { background: linear-gradient(90deg, #14213D 0%, #1F4E9C 100%); color: #fff;
  padding: 0.8rem 1.4rem; border-radius: 4px; display: flex; align-items: center;
  justify-content: space-between; margin: 0; }
.j2a-header .title { font-size: 1.35rem; font-weight: 700; letter-spacing: -0.01em; }
.j2a-header .sub { font-size: 0.85rem; color: #C9D6EE; margin-top: 0.15rem; }
.j2a-header .right { text-align: right; }
.j2a-header .meta { font-size: 0.78rem; color: #C9D6EE; margin-top: 0.35rem; }
.j2a-header .badge { font-size: 0.75rem; border: 1px solid rgba(255,255,255,0.45);
  padding: 0.15rem 0.55rem; border-radius: 3px; margin-left: 0.35rem; color: #E4ECFA; }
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


def run_convert(
    settings, jenkinsfile: str, lib_zip: bytes | None, source_name: str = "붙여넣기"
) -> dict:
    """`j2a convert`와 같은 흐름으로 변환하고 기록을 남긴다.

    화면에 쓸 값(모두 마스킹)을 돌려준다.
    """
    shared_lib = load_shared_lib_zip(lib_zip) if lib_zip is not None else None
    prepare(settings, "bedrock", "actionlint")
    try:
        state = run_conversion(jenkinsfile, graph=build_graph(), shared_lib=shared_lib)
    except GuideIndexMissing as exc:
        raise StopRequest(f"{exc} 먼저 `j2a index`를 실행하세요.") from exc
    save_conversion(state, source_name, "ui")
    result = state.get("result")
    passed = not state.get("validation_errors") and result is not None
    return {
        "jenkinsfile": mask(state.get("jenkinsfile") or jenkinsfile),
        "yaml": mask(result.workflow_yaml) if result is not None else None,
        "citations": list(result.citations) if result is not None else [],
        "report": build_report(state),
        "passed": passed,
    }


def _cite_badge(source: str) -> str:
    text = html.escape(mask(source))
    return f'<span class="cite">{text}</span>'


def yaml_table(yml: str, citations) -> tuple[str, list]:
    """yml 줄마다 출처를 붙인 HTML 표. (HTML, 줄을 찾지 못한 인용).

    근거는 줄 오른쪽 칸에 초록 배지(`파일:줄`)로 하나씩 보인다.
    """
    rows, unplaced = annotate(yml, citations)
    head = '<tr><th class="no">줄</th><th>yml</th><th class="src">근거 (파일:줄)</th></tr>'
    body = "".join(
        "<tr>"
        f'<td class="no">{row.number}</td>'
        f'<td class="code">{html.escape(mask(row.text)) or "&nbsp;"}</td>'
        f'<td class="src">{"".join(_cite_badge(s) for s in row.sources)}</td>'
        "</tr>"
        for row in rows
    )
    table = (
        f'<div class="j2a-yml-wrap"><table class="j2a-yml">'
        f"<thead>{head}</thead><tbody>{body}</tbody></table></div>"
    )
    return YAML_TABLE_CSS + table, unplaced


def show_convert_result(out: dict, key: str = "convert") -> None:
    """변환 결과 화면. 변환 탭과 변환 기록 탭이 같이 쓴다(key로 위젯 이름을 나눈다)."""
    if out["passed"]:
        st.success("변환과 검증(actionlint·인용 검사)을 통과했습니다.")
    else:
        st.error("검증을 3회 시도했지만 통과하지 못했습니다. 이 결과는 PR로 만들 수 없습니다.")

    left, right = st.columns([2, 3])  # yml 표(근거 칸 포함)에 더 넓은 자리를 준다
    with left:
        st.subheader("원본 Jenkinsfile")
        st.code(out["jenkinsfile"], language="groovy", line_numbers=True)
    with right:
        st.subheader("워크플로 yml" if out["passed"] else "마지막 yml (검증 실패)")
        if out["yaml"] is None:
            st.info("yml이 없습니다.")
        else:
            st.caption("각 줄 오른쪽 '근거' 칸의 초록 배지가 그 줄의 출처(`파일:줄`)입니다.")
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
            key=f"{key}_download_yml",
        )
    with col_report:
        st.download_button(
            "보고서 다운로드",
            data=out["report"] + "\n",
            file_name=f"{name}.report.md",
            mime="text/markdown",
            key=f"{key}_download_report",
        )
    st.divider()
    st.markdown(out["report"])


def convert_tab(settings) -> None:
    st.caption(
        "Jenkinsfile을 붙여 넣거나 올리면 GitHub Actions 워크플로로 바꾸고, "
        "yml 줄마다 근거를 표시합니다."
    )
    source_col, option_col = st.columns([3, 2])
    with source_col, st.container(border=True):
        st.markdown("**① Jenkinsfile**")
        mode = st.radio(
            "입력 방식",
            [PASTE, UPLOAD],
            horizontal=True,
            key="jenkinsfile_mode",
            label_visibility="collapsed",
        )
        if mode == UPLOAD:
            uploaded = st.file_uploader("Jenkinsfile 업로드", key="jenkinsfile_upload")
            text = uploaded.getvalue().decode("utf-8") if uploaded is not None else ""
            source_name = uploaded.name if uploaded is not None else UPLOAD
        else:
            text = st.text_area(
                "Jenkinsfile 붙여 넣기",
                height=220,
                key="jenkinsfile_text",
                label_visibility="collapsed",
                placeholder="pipeline { ... }",
            )
            source_name = PASTE
    with option_col, st.container(border=True):
        st.markdown("**② 실행**")
        clicked = st.button("변환", type="primary", key="convert_button", width="stretch")
        st.caption("actionlint와 인용 검사를 통과할 때까지 최대 3회 시도합니다.")
        with st.expander("고급 기능", expanded=False):
            lib = st.file_uploader(
                "Shared Library: vars/·src/ 구조를 그대로 묶은 zip",
                type=["zip"],
                key="lib_upload",
            )
            st.caption("없으면 Shared Library 호출은 TODO로 남깁니다.")
    if clicked:
        if not text.strip():
            st.warning("Jenkinsfile을 붙여 넣거나 올리세요.")
        else:
            log_event("ui.convert", chars=len(text), lib=lib is not None)
            try:
                with st.spinner("변환하고 검증하는 중입니다… (1~2분 걸릴 수 있습니다)"):
                    out = run_convert(
                        settings,
                        text.replace("\r\n", "\n"),
                        lib.getvalue() if lib else None,
                        source_name,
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
    with st.form("ask_form", clear_on_submit=True, border=True):
        text_col, button_col = st.columns([6, 1], vertical_alignment="bottom")
        with text_col:
            question = st.text_area(
                "질문",
                key="ask_input",
                height=80,
                label_visibility="collapsed",
                placeholder="질문을 입력하세요 (Ctrl+Enter로 보내기)",
            )
        with button_col:
            submitted = st.form_submit_button(
                "질문하기",
                type="primary",
                icon=":material/forum:",
                width="stretch",
                key="ask_button",
            )
    if submitted and question and question.strip():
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


# --- 변환 기록 탭 ------------------------------------------------------------


def record_label(record: dict) -> str:
    when = record.get("created_at", "")[:19].replace("T", " ")
    status = "통과" if record.get("passed") else "실패"
    return mask(
        f"{when} UTC · {record.get('source_name', '-')} · {status} "
        f"(시도 {record.get('attempts', '-')}회) · {record.get('via', '-').upper()} · "
        f"{record.get('request_id', '')[:8]}"
    )


def history_tab() -> None:
    st.caption(
        f"`j2a convert`와 변환 탭의 결과를 최근 {MAX_RECORDS}개까지 보관합니다. "
        "모두 마스킹한 뒤 저장합니다."
    )
    records = list_records()
    if not records:
        st.info("아직 변환 기록이 없습니다.")
        return
    index = st.selectbox(
        f"변환 기록 ({len(records)}건, 최신순)",
        range(len(records)),
        format_func=lambda i: record_label(records[i]),
        key="history_select",
    )
    record = records[index]
    out = {
        "jenkinsfile": mask(record.get("jenkinsfile") or ""),
        "yaml": mask(record["yaml"]) if record.get("yaml") is not None else None,
        "citations": [Citation(**c) for c in record.get("citations") or []],
        "report": mask(record.get("report") or ""),
        "passed": bool(record.get("passed")),
    }
    show_convert_result(out, key="history")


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


def header_html(settings) -> str:
    """상단 헤더: 시스템 이름, 메뉴, 환경, 가이드 색인 상태. 표시만 하고 판정은 하지 않는다."""
    manifest = read_manifest(settings.chroma_persist_dir) or {}
    if manifest:
        index_info = (
            f"가이드 색인 {manifest.get('indexed_at', '-')} · chunk {manifest.get('chunks', '-')}개"
        )
    else:
        index_info = "가이드 색인 없음"
    index_info = html.escape(mask(index_info))
    return (
        HEADER_CSS
        + '<div class="j2a-header"><div>'
        + '<div class="title">J2A · Jenkins → GitHub Actions 전환 포털</div>'
        + '<div class="sub">변환: Jenkinsfile → 워크플로 yml · 질문하기: 전환 관련 질의응답'
        + " · 변환 기록: 최근 변환 다시 보기</div>"
        + '</div><div class="right">'
        + '<span class="badge">DEMO</span><span class="badge">localhost 전용</span>'
        + '<span class="badge">비밀값 마스킹</span>'
        + f'<div class="meta">{index_info}</div>'
        + "</div></div>"
    )


def main() -> None:
    st.set_page_config(
        page_title="J2A · Jenkins → GitHub Actions 전환",
        page_icon="🔁",
        layout="wide",
    )
    settings = load_settings()
    setup_logging(settings)
    st.html(header_html(settings))
    if not index_gate(settings):
        st.stop()
    tab_convert, tab_ask, tab_history = st.tabs(["변환", "질문하기", "변환 기록"])
    with tab_convert:
        convert_tab(settings)
    with tab_ask:
        ask_tab(settings)
    with tab_history:
        history_tab()


main()

"""j2a 웹 UI (SERVICE.md 3.5절). 실행: `uv run streamlit run ui/app.py`

CLI와 같은 함수(`run_conversion`, `build_report` 등)를 부른다. 변환·질의응답 로직을 여기에 따로
만들지 않고, 화면 배치만 한다. 화면에 내보내는 텍스트는 모두 `mask()`를 거친다.
"""

import html

import streamlit as st

from j2a.config import ConfigError, load_settings
from j2a.graph.agents.qa import NO_SOURCES, group_sources
from j2a.graph.builder import (
    build_graph,
    list_pending,
    load_pending,
    resume_pr,
    review_view,
    run_conversion,
    run_pr_from_conversion,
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
from j2a.graph.state import Citation
from j2a.history import MAX_RECORDS, list_records, save_conversion
from j2a.llm import get_embeddings
from j2a.logging_setup import log_event, setup_logging
from j2a.masking import mask
from j2a.naming import InvalidName, normalize_name
from j2a.rag.allowlist import AllowlistError
from j2a.rag.index import EmbeddingFailed, run_index
from j2a.rag.lock import IndexBusy, index_running
from j2a.rag.manifest import IndexOutdated, ensure_index_current, read_manifest
from j2a.sample_gen import FEATURES, MAX_REQUEST_CHARS, GenerationError, generate_jenkinsfile
from j2a.shared_lib import SharedLibError, load_shared_lib_zip
from j2a.tools.github_mcp import check_tool_names
from j2a.tools.guide_search import GuideIndexMissing
from j2a.yaml_lines import annotate

DEFAULT_NAME = "ci"
PASTE = "붙여넣기"
UPLOAD = "업로드"
GENERATE = "LLM으로 생성"
GENERATED_SOURCE = "LLM 생성"  # 변환 기록의 입력 이름
FEATURE_LABELS = {f.id: f.label for f in FEATURES}
PANEL_HEIGHT = 560  # 원본 Jenkinsfile·워크플로 yml 패널 높이(px). 넘치면 안에서 스크롤
YAML_TABLE_CSS = """
<style>
.j2a-yml-wrap { background: #fff; border: 1px solid #D5DBE4; border-radius: 0.5rem;
  padding: 0 0 0.5rem; overflow-x: auto; box-sizing: border-box; }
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

    화면에 쓸 값(모두 마스킹)을 돌려준다. `state`는 [PR 만들기]가 다시 변환하지 않고 이어 가도록
    남기는 변환 상태다(입력은 진입 노드에서 이미 마스킹됨). 화면에는 내보내지 않는다.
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
        "source_name": source_name,
        "state": {
            key: state.get(key)
            for key in ("jenkinsfile", "shared_lib", "result", "converter_messages", "attempts")
        },
    }


def _cite_badge(source: str) -> str:
    text = html.escape(mask(source))
    return f'<span class="cite">{text}</span>'


def yaml_table(yml: str, citations, height: int | None = None) -> tuple[str, list]:
    """yml 줄마다 출처를 붙인 HTML 표. (HTML, 줄을 찾지 못한 인용).

    근거는 줄 오른쪽 칸에 초록 배지(`파일:줄`)로 하나씩 보인다. height(px)를 주면 그 높이로
    고정하고 안에서 스크롤한다(머리글은 고정).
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
    style = f' style="height: {height}px; overflow-y: auto;"' if height else ""
    table = (
        f'<div class="j2a-yml-wrap"{style}><table class="j2a-yml">'
        f"<thead>{head}</thead><tbody>{body}</tbody></table></div>"
    )
    return YAML_TABLE_CSS + table, unplaced


def show_convert_result(out: dict, key: str = "convert") -> None:
    """변환 결과 화면. 변환 탭과 변환 기록 탭이 같이 쓴다(key로 위젯 이름을 나눈다)."""
    if out["passed"]:
        st.success("변환과 검증(actionlint·인용 검사)을 통과했습니다.")
    else:
        st.error("검증을 3회 시도했지만 통과하지 못했습니다. 이 결과는 PR로 만들 수 없습니다.")

    name = out.get("name") or DEFAULT_NAME
    ratio = [2, 3]  # yml 표(근거 칸 포함)에 더 넓은 자리를 준다
    # 머리글 줄과 본문 줄을 따로 두어 두 패널의 시작 위치와 높이를 맞춘다
    head_left, head_right = st.columns(ratio, vertical_alignment="bottom")
    with head_left:
        st.subheader("원본 Jenkinsfile")
    with head_right:
        title_col, button_col = st.columns([3, 1], vertical_alignment="bottom")
        with title_col:
            st.subheader(
                "워크플로 yml" if out["passed"] else "마지막 yml (검증 실패)",
                help="각 줄 오른쪽 '근거' 칸의 초록 배지가 그 줄의 출처(`파일:줄`)입니다.",
            )
        with button_col:
            st.download_button(
                "yml 다운로드",
                data=out["yaml"] or "",
                file_name=f"{name}.yml",
                mime="text/yaml",
                disabled=not out["passed"],
                icon=":material/download:",
                width="stretch",
                key=f"{key}_download_yml",
            )
    left, right = st.columns(ratio)
    with left:
        st.code(out["jenkinsfile"], language="groovy", line_numbers=True, height=PANEL_HEIGHT)
    with right:
        if out["yaml"] is None:
            st.info("yml이 없습니다.")
        else:
            table, unplaced = yaml_table(out["yaml"], out["citations"], height=PANEL_HEIGHT)
            st.html(table)
            if unplaced:
                st.caption("줄을 찾지 못한 인용")
                st.markdown(
                    "\n".join(f"- `{mask(c.yaml_path)}` → `{mask(c.source)}`" for c in unplaced)
                )

    with st.container(border=True):
        title_col, button_col = st.columns([5, 1], vertical_alignment="center")
        with title_col:
            st.subheader("변환 보고서")
        with button_col:
            st.download_button(
                "보고서 다운로드",
                data=out["report"] + "\n",
                file_name=f"{name}.report.md",
                mime="text/markdown",
                icon=":material/download:",
                width="stretch",
                key=f"{key}_download_report",
            )
        st.markdown(report_body(out["report"]))


def report_body(report: str) -> str:
    """화면용 보고서 본문. 위에 '변환 보고서' 머리글이 있으므로 맨 앞 # 제목은 빼거나 낮춘다.

    다운로드 파일은 원문 그대로 둔다.
    """
    first, _, rest = report.partition("\n")
    if first.strip() == "# 변환 보고서":
        return rest
    if first.startswith("# "):
        return f"**{first[2:]}**\n{rest}"
    return report


def generate_input(settings) -> str:
    """LLM으로 테스트용 Jenkinsfile을 만드는 입력 (SERVICE.md 3.5절). 편집 칸의 텍스트를 돌려준다.

    생성 로직은 `sample_gen.generate_jenkinsfile`에 있고, 여기서는 화면만 배치한다.
    """
    st.info(
        "이 사이트는 모의 프로젝트입니다. 이 기능은 변환을 시험할 **테스트용 Jenkinsfile**을 "
        "손쉽게 만들기 위한 것이며, 실제 파이프라인이 아닙니다. 항목을 고르고 추가 요청을 적은 뒤 "
        "[생성]을 누르면 LLM이 Jenkinsfile을 만들어 아래 편집 칸에 넣습니다.",
        icon=":material/science:",
    )
    features = st.pills(
        "포함할 항목 (여러 개 선택)",
        list(FEATURE_LABELS),
        format_func=FEATURE_LABELS.get,
        selection_mode="multi",
        key="gen_features",
    )
    request = st.text_area(
        "추가 요청 (선택)",
        height=80,
        max_chars=MAX_REQUEST_CHARS,
        key="gen_request",
        placeholder="예: Gradle로, stage는 5개 정도, 실패하면 메신저 알림",
    )
    if st.button("생성", icon=":material/auto_awesome:", key="gen_button"):
        log_event("ui.generate", features=features, request_chars=len(request))
        try:
            prepare(settings, "bedrock")
            with st.spinner("Jenkinsfile을 만드는 중입니다…"):
                result = generate_jenkinsfile(features, request)
        except (StopRequest, GenerationError) as exc:
            st.error(mask(str(exc)))
        else:
            # 편집 칸(아래 위젯)을 만들기 전이므로 값을 바로 넣을 수 있다
            st.session_state["gen_text"] = result.jenkinsfile
            st.session_state["gen_meta"] = {
                "features": list(features),
                "notes": result.notes,
                "missing": result.missing,
            }
    meta = st.session_state.get("gen_meta")
    text = st.text_area(
        "생성 결과 (고쳐서 써도 됩니다)",
        height=260,
        key="gen_text",
        placeholder="[생성]을 누르면 여기에 Jenkinsfile이 들어갑니다.",
    )
    if meta is not None:
        if meta["notes"]:
            st.caption(meta["notes"])
        found = [FEATURE_LABELS[f] for f in meta["features"]]
        found = [label for label in found if label not in meta["missing"]]
        if found:
            st.caption("고른 항목 확인: " + ", ".join(found))
        if meta["missing"]:
            st.warning("생성 결과에서 찾지 못한 항목: " + ", ".join(meta["missing"]))
        if "shared_lib" in meta["features"]:
            st.caption("Shared Library zip 없이 변환하면 그 호출은 TODO로 남습니다.")
    return text


def jenkinsfile_input(settings) -> tuple[str, str]:
    """Jenkinsfile 붙여넣기·업로드·LLM 생성 입력. (텍스트, 입력 이름)."""
    st.markdown("**① Jenkinsfile**")
    mode = st.radio(
        "입력 방식",
        [PASTE, UPLOAD, GENERATE],
        horizontal=True,
        key="jenkinsfile_mode",
        label_visibility="collapsed",
    )
    if mode == UPLOAD:
        uploaded = st.file_uploader("Jenkinsfile 업로드", key="jenkinsfile_upload")
        text = uploaded.getvalue().decode("utf-8") if uploaded is not None else ""
        return text, uploaded.name if uploaded is not None else UPLOAD
    if mode == GENERATE:
        return generate_input(settings), GENERATED_SOURCE
    text = st.text_area(
        "Jenkinsfile 붙여 넣기",
        height=220,
        key="jenkinsfile_text",
        label_visibility="collapsed",
        placeholder="pipeline { ... }",
    )
    return text, PASTE


def convert_tab(settings) -> None:
    st.caption(
        "Jenkinsfile을 붙여 넣거나 올리면(테스트용은 LLM으로 생성) "
        "GitHub Actions 워크플로로 바꾸고, yml 줄마다 근거를 표시합니다. "
        "통과한 결과는 사람이 승인한 뒤 PR로 만들 수 있습니다."
    )
    source_col, option_col = st.columns([3, 2])
    with source_col, st.container(border=True):
        text, source_name = jenkinsfile_input(settings)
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
            st.warning("Jenkinsfile을 붙여 넣거나 올리거나 생성하세요.")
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
                st.session_state.pop("pr", None)  # 새 변환이면 이전 PR 진행은 버린다
            except (StopRequest, SharedLibError) as exc:
                st.session_state.pop("convert", None)
                st.session_state.pop("pr", None)
                st.error(mask(str(exc)))
    if "convert" not in st.session_state:
        return
    if notice := st.session_state.pop("pr_notice", None):
        st.warning(notice)
    current = st.session_state.get("pr")
    if current is not None and current["view"] is not None:
        # 승인 화면에 같은 yml·근거·보고서가 나오므로 변환 결과 화면 대신 보여 준다
        st.divider()
        reviewer = reviewer_input("pr_reviewer")
        show_review_screen(settings, current, reviewer, prefix="", session_key="pr")
        return
    out = st.session_state["convert"]
    show_convert_result(out)
    if out["passed"]:
        st.divider()
        pr_section(settings, out, current)


# --- 변환 탭: PR 만들기 ------------------------------------------------------
# 흐름: 변환 통과 → [PR 만들기](run_pr_from_conversion: 다시 검증 후 승인 화면에서 멈춤)
# → 승인·수정·거부 → resume_pr. CLI `j2a pr`과 같은 그래프·검사·결정 함수(approve_decision 등)를
# 쓴다. 자동 승인은 없다.


def pr_graph(saver):
    return build_graph(checkpointer=saver)


def pr_snapshot(state: dict, source_name: str, step: int = 0) -> dict:
    """화면에 쓸 PR 요청 상태(모두 마스킹). 승인 화면에서 멈췄으면 view가 있다."""
    view = review_view(state)
    status = state.get("pr_status")
    if view is None:
        save_conversion(state, source_name, "ui")
    return {
        "request_id": state.get("request_id"),
        "source_name": source_name,
        "step": step,  # 결정마다 늘려 편집 칸 등 위젯을 새 화면 값으로 다시 만든다
        "view": view,
        "status": status,
        "answer": mask(state.get("answer") or ""),
        "url": mask(state.get("pr_url") or ""),
        "report": build_report(state) if view is None else "",
    }


def pr_ready(settings) -> None:
    """`j2a pr`·`j2a resume`과 같은 사전 검사: 색인 해시, 필수 설정, GitHub tool 목록."""
    prepare(settings, "bedrock", "actionlint", "github")
    try:
        check_tool_names(settings.github_tools)
    except ConfigError as exc:
        raise StopRequest(str(exc)) from exc


def start_pr(settings, conversion: dict, form: dict) -> dict:
    """`j2a pr`과 같은 사전 검사 뒤, 변환 결과를 다시 검증해 승인 화면까지 진행한다."""
    repo = normalize_repo(form["repo"])
    if repo is None:
        raise StopRequest("저장소는 owner/repo 형식이어야 합니다.")
    try:
        normalize_name(form["name"] or None)
    except InvalidName as exc:
        raise StopRequest(str(exc)) from exc
    pr_ready(settings)
    with open_checkpointer(settings.checkpoint_db) as saver:
        try:
            state = run_pr_from_conversion(
                conversion["state"],
                repo,
                pr_graph(saver),
                base=form["base"] or DEFAULT_BASE,
                name=form["name"] or None,
            )
        except GuideIndexMissing as exc:
            raise StopRequest(f"{exc} 먼저 `j2a index`를 실행하세요.") from exc
    return pr_snapshot(state, conversion["source_name"])


def decide_pr(settings, current: dict, decision: dict) -> dict:
    """승인 화면의 결정을 넣어 이어 간다. 결정은 Human Review 노드가 코드로 검사한다.

    다른 탭이나 CLI에서 이미 처리한 요청이면 이어 가지 않고 StopRequest를 낸다.
    """
    with open_checkpointer(settings.checkpoint_db) as saver:
        graph = pr_graph(saver)
        if load_pending(current["request_id"], graph) is None:
            raise StopRequest(
                mask(
                    f"이미 처리된 요청입니다: {current['request_id']}. "
                    "다른 화면이나 CLI에서 결정했을 수 있습니다."
                )
            )
        state = resume_pr(current["request_id"], decision, graph)
    return pr_snapshot(state, current["source_name"], current["step"] + 1)


def show_review_screen(
    settings, current: dict, reviewer: str, prefix: str, session_key: str
) -> None:
    """승인 화면 (SERVICE.md 3.2절): 대상, yml과 근거, 보고서, PR 본문, 편집기, 결정 버튼.

    변환 탭과 승인 대기 탭이 같이 쓴다. prefix는 위젯 key 앞에 붙여 두 탭의 위젯을 나누고,
    결정 결과는 session_key에, 이미 처리된 요청 안내는 `<session_key>_notice`에 둔다.
    """
    view = current["view"]
    step = f"{current['request_id'][:8]}_{current['step']}"
    st.subheader("승인 화면")
    st.markdown(
        mask(
            f"- 요청 ID `{view['request_id']}`\n"
            f"- 저장소 `{view['repo']}` (base `{view['base']}`)\n"
            f"- 브랜치 `{view['branch']}`\n"
            f"- 파일 `{view['path']}`\n"
            f"- PR 제목 {view['title']}"
        )
    )
    if view["overwrite"]:
        st.warning(mask(f"{view['path']}이 이미 있습니다. 승인하면 기존 파일을 덮어씁니다."))
    if view["notice"]:
        st.info(view["notice"])
    if view["edit_errors"]:
        st.error(
            "수정 검증에 실패했습니다. yml을 다시 고쳐야 승인할 수 있습니다.\n\n"
            + "\n".join(f"- {e}" for e in view["edit_errors"])
        )
    table, _ = yaml_table(view["yaml"], [Citation(**c) for c in view["citations"]])
    st.caption("각 줄 오른쪽 '근거' 칸의 초록 배지가 그 줄의 출처(`파일:줄`)입니다.")
    st.html(table)
    with st.expander("변환 보고서"):
        st.markdown(view["report"])
    with st.expander("PR 본문 미리 보기"):
        st.markdown(view["body"])

    with st.form(f"{prefix}pr_edit_form_{step}"):
        st.markdown(
            "**수정** (고친 yml은 actionlint·`uses` allowlist·secret 이름·`runs-on` 라벨 "
            "검사를 다시 거칩니다)"
        )
        new_yaml = st.text_area(
            "yml", value=view["yaml"], height=320, key=f"{prefix}pr_edit_yaml_{step}"
        )
        new_title = st.text_input(
            "PR 제목", value=view["title"], key=f"{prefix}pr_edit_title_{step}"
        )
        new_body = st.text_area(
            "PR 본문", value=view["body"], height=200, key=f"{prefix}pr_edit_body_{step}"
        )
        new_name = st.text_input(
            "워크플로 이름 (영문 소문자·숫자·-)",
            value=view["name"] or "",
            key=f"{prefix}pr_edit_name_{step}",
        )
        edit_clicked = st.form_submit_button("수정 반영", disabled=not reviewer)

    approve_col, reject_col = st.columns(2)
    with approve_col, st.container(border=True):
        confirm = True
        if view["overwrite"]:
            confirm = st.checkbox(
                "기존 파일을 덮어쓰는 것을 확인했습니다", key=f"{prefix}pr_overwrite_{step}"
            )
        approve_clicked = st.button(
            "승인하고 PR 만들기",
            type="primary",
            key=f"{prefix}pr_approve_{step}",
            disabled=not reviewer or bool(view["edit_errors"]) or not confirm,
        )
    with reject_col, st.container(border=True):
        sure = st.checkbox("PR을 만들지 않고 끝냅니다", key=f"{prefix}pr_reject_confirm_{step}")
        reject_clicked = st.button(
            "거부", key=f"{prefix}pr_reject_{step}", disabled=not reviewer or not sure
        )
    if not reviewer:
        st.caption("결정하려면 위의 '결정자 이름'을 입력하세요.")

    decision = None
    if edit_clicked:
        decision = edit_decision(
            reviewer, yaml=new_yaml, title=new_title, body=new_body, name=new_name
        )
    elif approve_clicked:
        decision = approve_decision(view, reviewer, confirm_overwrite=confirm)
    elif reject_clicked:
        decision = reject_decision(reviewer)
    if decision is not None:
        log_event("ui.pr_decision", request_id=current["request_id"], decision=decision["decision"])
        try:
            with st.spinner("처리하는 중입니다…"):
                st.session_state[session_key] = decide_pr(settings, current, decision)
        except StopRequest as exc:
            st.session_state.pop(session_key, None)
            st.session_state[f"{session_key}_notice"] = str(exc)
        st.rerun()


def show_pr_result(current: dict) -> None:
    status = current["status"]
    if status == "created":
        st.success(f"PR을 만들었습니다: {current['url'] or '링크를 읽지 못했습니다'}")
        if current["url"].startswith("https://"):
            st.link_button("PR 열기", current["url"])
    elif status == "rejected":
        st.info(current["answer"] or "거부했습니다. PR을 만들지 않았습니다.")
    else:
        st.error(current["answer"] or "PR 요청이 실패했습니다.")
        if current["report"]:
            with st.expander("변환 보고서"):
                st.markdown(current["report"])


def reviewer_input(key: str) -> str:
    """결정자 이름 입력 칸. 데모에서는 이 이름을 승인 로그의 결정한 사람으로 남긴다."""
    return st.text_input(
        "결정자 이름 (승인 로그에 기록합니다)", key=key, placeholder="홍길동"
    ).strip()


def pr_section(settings, out: dict, current: dict | None) -> None:
    """검증을 통과한 변환 결과 아래의 PR 만들기 영역."""
    st.subheader("이 결과로 PR 만들기")
    st.caption(
        "위 yml을 다시 검증한 뒤 승인 화면에서 멈춥니다. 사람이 승인해야 PR을 만들고, "
        "승인 전에는 GitHub에 쓰지 않습니다."
    )
    if current is not None:
        show_pr_result(current)
    with st.container(border=True):
        reviewer_input("pr_reviewer")
        repo_col, base_col, name_col = st.columns(3)
        with repo_col:
            repo = st.text_input("저장소 (owner/repo)", key="pr_repo")
        with base_col:
            base = st.text_input("base 브랜치", value=DEFAULT_BASE, key="pr_base")
        with name_col:
            name = st.text_input("워크플로 이름 (비우면 ci)", key="pr_name")
        clicked = st.button("PR 만들기 (승인 화면 열기)", type="primary", key="pr_start")
    if not clicked:
        return
    log_event("ui.pr", source="convert")
    form = {"repo": repo, "base": base.strip(), "name": name.strip()}
    try:
        with st.spinner("다시 검증하고 저장소를 확인하는 중입니다…"):
            st.session_state["pr"] = start_pr(settings, out, form)
    except StopRequest as exc:
        st.error(mask(str(exc)))
        return
    st.rerun()


# --- 승인 대기 탭 (T40) -------------------------------------------------------
# `j2a resume`과 같은 list_pending·load_pending·resume_pr를 쓴다. 승인 대기 상태는 checkpointer에
# 있으므로 새로 고침이나 CLI 종료 뒤에도 여기서 이어 간다.


def pending_label(p) -> str:
    when = p.requested_at[:19].replace("T", " ")
    return mask(f"{p.request_id[:8]} · {p.repo} · {when} UTC · {p.branch or '-'}")


def pending_tab(settings) -> None:
    st.caption(
        "승인 화면에서 멈춘 PR 요청입니다. 브라우저를 새로 고치거나 `j2a pr`을 도중에 끝낸 "
        "요청도 여기서 이어 갈 수 있습니다."
    )
    try:
        pr_ready(settings)
    except StopRequest as exc:
        st.error(mask(str(exc)))
        return
    if notice := st.session_state.pop("pending_pr_notice", None):
        st.warning(notice)
    current = st.session_state.get("pending_pr")
    if current is not None and current["view"] is None:
        show_pr_result(current)  # 방금 끝낸 요청의 결과는 한 번만 보여 준다
        st.session_state.pop("pending_pr")
        current = None

    with open_checkpointer(settings.checkpoint_db) as saver:
        pending = list_pending(pr_graph(saver))
    by_id = {p.request_id: p for p in pending}
    if st.session_state.get("pending_select") not in by_id:
        st.session_state["pending_select"] = None  # 처리되어 목록에서 빠진 요청
    list_col, refresh_col = st.columns([5, 1], vertical_alignment="bottom")
    with list_col:
        chosen = st.selectbox(
            f"승인 대기 ({len(pending)}건, 최신순) · 요청 ID · 저장소 · 요청 시각 · 브랜치",
            list(by_id),
            format_func=lambda rid: pending_label(by_id[rid]),
            index=None,
            placeholder="이어 갈 요청을 고르세요" if pending else "승인 대기 요청이 없습니다",
            disabled=not pending,
            key="pending_select",
        )
    with refresh_col:
        st.button("새로 고침", icon=":material/refresh:", width="stretch", key="pending_refresh")
    if chosen is None:
        return

    with open_checkpointer(settings.checkpoint_db) as saver:
        state = load_pending(chosen, pr_graph(saver))
    if state is None:
        st.info("이미 처리된 요청입니다. [새로 고침]을 누르세요.")
        return
    # 다른 화면에서 고쳤을 수 있으므로 화면 값은 매번 checkpointer에서 다시 읽는다
    same = current is not None and current["request_id"] == chosen
    if not same:
        log_event("ui.pending_open", request_id=chosen)  # 고를 때 한 번만 남긴다
    current = pr_snapshot(state, f"resume {chosen[:8]}", current["step"] if same else 0)
    st.session_state["pending_pr"] = current
    st.divider()
    reviewer = reviewer_input("pending_reviewer")
    show_review_screen(settings, current, reviewer, prefix="pending_", session_key="pending_pr")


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
    except EmbeddingFailed as exc:
        log_event("index.failed", error=str(exc))
        st.error(mask(f"{exc}\n\n기존 색인과 allowlist는 그대로입니다."))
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
        + '<div class="sub">변환: Jenkinsfile → 워크플로 yml → 승인 후 PR'
        + " · 질문하기: 전환 관련 질의응답 · 승인 대기: 멈춘 PR 요청 이어 가기"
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
    tab_convert, tab_ask, tab_pending, tab_history = st.tabs(
        ["변환", "질문하기", "승인 대기", "변환 기록"]
    )
    with tab_convert:
        convert_tab(settings)
    with tab_ask:
        ask_tab(settings)
    with tab_pending:
        pending_tab(settings)
    with tab_history:
        history_tab()


main()

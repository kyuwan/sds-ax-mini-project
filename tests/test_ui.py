"""웹 UI 테스트 (T28~T29a). Streamlit `AppTest`로 실제 화면 스크립트를 돌린다.

LLM과 검증은 CLI 테스트처럼 가짜로 바꾼다. UI가 CLI와 같은 함수를 부르는지는, 모듈 속성을
바꿔치기한 가짜가 UI에서도 그대로 쓰이는 것으로 확인한다.
"""

import json
from pathlib import Path

import pytest
from fakes import fake_agent_model
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from streamlit.testing.v1 import AppTest

import j2a.graph.builder as builder_mod
from j2a.graph.agents.converter import build_converter
from j2a.graph.nodes import validator as validator_mod
from j2a.tools.github_mcp import ALLOWED_GITHUB_TOOLS

ROOT = Path(__file__).parent.parent
APP = str(ROOT / "ui" / "app.py")
FIXTURES = ROOT / "tests" / "fixtures"
JENKINSFILE_MIN = (FIXTURES / "Jenkinsfile.min").read_text(encoding="utf-8")
GUIDE = "data/guide/jenkins-to-actions.md"
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5
YML = (
    "on: push\n"
    "jobs:\n"
    "  build:\n"
    "    runs-on: [self-hosted, linux, x64, standard]\n"
    "    steps:\n"
    "      - run: make build\n"
)
CITATIONS = [
    {"yaml_path": "jobs.build.runs-on", "value": "self-hosted", "source": f"{GUIDE}:239"},
    {"yaml_path": "jobs.build.steps[0].run", "value": "make build", "source": "Jenkinsfile:7"},
]
TIMEOUT = 30


class OkSettings:
    log_level = "INFO"
    chroma_persist_dir = "chroma"
    github_tools = ALLOWED_GITHUB_TOOLS

    def __init__(self, checkpoint_db: str = ""):
        self.checkpoint_db = checkpoint_db  # 승인 대기 탭이 읽는다. 테스트마다 임시 경로

    def require(self, *groups):
        return None


@tool
def search_internal_guide(query: str) -> str:
    """가짜 가이드 검색."""
    return "가짜"


def result_msg(yml: str = YML) -> AIMessage:
    data = {
        "workflow_yaml": yml,
        "citations": CITATIONS,
        "todos": ["# TODO(j2a): retry(2) - 가이드에 매핑 없음"],
        "unconverted": [],
        "secrets_to_register": ["NEXUS_DEPLOY_USERNAME"],
    }
    return AIMessage(content=json.dumps(data, ensure_ascii=False))


@pytest.fixture
def ui_env(monkeypatch, tmp_path):
    """설정·색인 검사를 통과시키고, 가짜 그래프를 넣을 함수를 돌려준다."""
    import j2a.config as config_mod
    import j2a.rag.manifest as manifest_mod

    settings = OkSettings(str(tmp_path / "checkpoints" / "j2a.sqlite"))
    monkeypatch.setattr(config_mod, "load_settings", lambda: settings)
    monkeypatch.setattr(manifest_mod, "ensure_index_current", lambda persist_dir: None)
    real_build_graph = builder_mod.build_graph

    def use_converter(validations, messages=None):
        queue = list(validations)
        monkeypatch.setattr(validator_mod, "validate_workflow", lambda y: queue.pop(0))
        monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
        model = fake_agent_model(messages or [result_msg() for _ in validations])
        agent = build_converter(model=model, tools=[search_internal_guide])
        monkeypatch.setattr(
            builder_mod,
            "build_graph",
            lambda **kw: real_build_graph(converter_agent=agent, **kw),
        )
        return model

    return use_converter


def start() -> AppTest:
    return AppTest.from_file(APP, default_timeout=TIMEOUT).run()


def html_bodies(at: AppTest) -> str:
    return "\n".join(h.proto.body for h in at.get("html"))


def all_text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.code]
    parts += [e.value for e in at.error] + [s.value for s in at.success]
    parts += [c.value for c in at.caption] + [w.value for w in at.warning]
    return "\n".join(str(p) for p in parts) + "\n" + html_bodies(at)


def convert(at: AppTest, text: str) -> AppTest:
    at.text_area(key="jenkinsfile_text").input(text)
    return at.button(key="convert_button").click().run()


# --- 변환 탭 (T28) ------------------------------------------------------------


def test_convert_shows_sources_per_yml_line(ui_env):
    ui_env([[]])
    at = convert(start(), JENKINSFILE_MIN)

    assert not at.exception
    assert "통과" in at.success[0].value
    table = html_bodies(at)
    # runs-on 줄과 run 줄 옆에 각각의 출처가 붙는다
    assert "runs-on: [self-hosted, linux, x64, standard]</td>" in table
    assert f'<span class="cite">{GUIDE}:239</span>' in table
    assert '<span class="cite">Jenkinsfile:7</span>' in table
    # 원본은 왼쪽 코드 블록에
    assert any("pipeline" in c.value for c in at.code)
    # 근거 칸은 머리글이 있고, 긴 yml 줄에 밀려 화면 밖으로 나가지 않게 너비를 고정한다
    assert '<th class="src">근거 (파일:줄)</th>' in table
    assert "table-layout: fixed" in table and "white-space: pre-wrap" in table


def test_convert_shows_report_sections_and_downloads(ui_env):
    ui_env([[]])
    at = convert(start(), JENKINSFILE_MIN)

    text = all_text(at)
    sections = ("변환 항목과 출처", "TODO", "미변환 항목과 이유", "등록해야 할 secret", "검증 결과")
    for section in sections:
        assert section in text
    assert "NEXUS_DEPLOY_USERNAME" in text
    labels = {d.label: d for d in at.get("download_button")}
    assert set(labels) == {"yml 다운로드", "보고서 다운로드"}


def test_convert_failure_shows_report_and_disables_yml(ui_env):
    ui_env([["4:5: 오류"]] * 3)
    at = convert(start(), JENKINSFILE_MIN)

    assert not at.exception
    assert "3회" in at.error[0].value
    assert "마지막 yml" in all_text(at)
    yml_button = next(d for d in at.get("download_button") if d.label == "yml 다운로드")
    assert yml_button.proto.disabled


def test_convert_masks_input_and_output(ui_env):
    ui_env([[]], messages=[result_msg(YML + f"    env:\n      T: {FAKE_TOKEN}\n")])
    at = convert(start(), JENKINSFILE_MIN + f"\n// token {FAKE_TOKEN}\n")

    assert FAKE_TOKEN not in all_text(at)


def test_convert_empty_input_warns(ui_env):
    model = ui_env([])
    at = convert(start(), "   ")

    assert "Jenkinsfile" in at.warning[0].value
    assert model.seen == []


def test_convert_stops_when_index_outdated(ui_env, monkeypatch):
    import j2a.rag.manifest as manifest_mod
    from j2a.rag.manifest import IndexOutdated

    model = ui_env([[]])
    at = start()

    def outdated(persist_dir):
        raise IndexOutdated("가이드가 변경되었습니다. `j2a index`를 실행하세요.")

    monkeypatch.setattr(manifest_mod, "ensure_index_current", outdated)
    at = convert(at, JENKINSFILE_MIN)

    assert "가이드가 변경되었습니다" in all_text(at)
    assert model.seen == []


# --- 질문하기 탭 (T29) --------------------------------------------------------


SECTION = "11. 자격 증명 (withCredentials → secrets)"
JENKINSFILE_SECRET = (FIXTURES / "Jenkinsfile.secret").read_text(encoding="utf-8")
SECRET_VALUES = ["Fake-Pass-1234!", "AKIAIOSFODNN7EXAMPLE", "FakeUrlPass99"]


def guard_decision(in_scope=True, intent="qa", reason="이유"):
    from j2a.graph.state import GuardDecision

    return GuardDecision(in_scope=in_scope, intent=intent, repo=None, reason=reason)


@pytest.fixture
def ask_env(ui_env, monkeypatch):
    """가짜 Guard와 가짜 QA 노드로 만든 그래프를 넣는다. QA 노드가 받은 입력을 돌려준다."""
    from fakes import FakeGuardModel

    from j2a.graph.agents.qa import format_answer
    from j2a.graph.state import CheckedSource, QAResult

    seen: list[str] = []

    def setup(decision, answer="secret으로 옮깁니다."):
        def qa_node(state):
            seen.append(state["user_input"])
            result = QAResult(
                answer=answer + f" 입력 길이 {len(state['user_input'])}",
                sources=[
                    CheckedSource(kind="guide", ref=f"{GUIDE}:226", title=SECTION),
                    CheckedSource(kind="guide", ref=f"{GUIDE}:239", title=SECTION),
                ],
                dropped=[],
            )
            return {"qa_result": result, "answer": format_answer(result)}  # 실제 노드와 같음

        real_build_graph = builder_mod.build_graph
        graph = real_build_graph(
            converter_agent=object(), guard_model=FakeGuardModel(decision), qa_node=qa_node
        )

        def build_graph(**kw):
            # 승인 대기 탭은 checkpointer를 붙인 그래프로 목록만 읽는다
            return real_build_graph(converter_agent=object(), **kw) if kw else graph

        monkeypatch.setattr(builder_mod, "build_graph", build_graph)
        return seen

    return setup


def ask(at: AppTest, question: str) -> AppTest:
    at.text_area(key="ask_input").input(question)
    return at.button(key="ask_button").click().run()


def test_ask_shows_answer_with_grouped_sources(ask_env):
    seen = ask_env(guard_decision())
    at = ask(start(), "withCredentials는 Actions에서 어떻게 써?")

    assert not at.exception
    assert seen == ["withCredentials는 Actions에서 어떻게 써?"]
    text = all_text(at)
    assert "secret으로 옮깁니다." in text
    # 같은 섹션의 줄은 한 줄로 묶는다 (CLI format_answer와 같은 함수)
    assert f"{GUIDE}:226, 239 ({SECTION})" in text


def test_ask_out_of_scope_shows_refusal(ask_env):
    seen = ask_env(guard_decision(False, "refuse", "날씨 질문"))
    at = ask(start(), "오늘 서울 날씨 어때?")

    assert seen == []
    assert "죄송합니다" in at.warning[0].value
    assert "날씨 질문" in at.warning[0].value


def test_ask_hides_secret_values_from_screen(ask_env):
    seen = ask_env(guard_decision())
    at = ask(start(), "이 파일 설명해줘\n" + JENKINSFILE_SECRET)

    text = all_text(at)
    for value in SECRET_VALUES:
        assert value not in text  # 화면(질문 다시 보기·답변)에 없음
        assert value not in seen[0]  # 그래프에도 마스킹된 입력만 들어감


def test_ask_keeps_history(ask_env):
    ask_env(guard_decision())
    at = ask(start(), "첫 질문")
    at = ask(at, "두 번째 질문")

    text = all_text(at)
    assert "첫 질문" in text and "두 번째 질문" in text


def test_ask_guard_failure_shows_error(ask_env):
    ask_env(RuntimeError("bedrock down"))
    at = ask(start(), "withCredentials?")

    assert not at.exception
    assert at.error


# --- 다시 색인 버튼 (T29a) ----------------------------------------------------


@pytest.fixture
def indexed(workspace, monkeypatch):
    """임시 작업 폴더를 가짜 임베딩으로 색인해 둔다. UI의 [다시 색인]도 같은 임베딩을 쓴다."""
    from langchain_core.embeddings import DeterministicFakeEmbedding

    import j2a.llm as llm_mod
    from j2a.rag.index import run_index

    embeddings = DeterministicFakeEmbedding(size=8)
    monkeypatch.setattr(llm_mod, "get_embeddings", lambda settings: embeddings)
    run_index(embeddings, str(workspace / "chroma"))
    return workspace


def edit_guide(workspace, old: str, new: str) -> None:
    guide = workspace / GUIDE
    text = guide.read_text(encoding="utf-8")
    assert old in text
    guide.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_tabs_open_when_index_current(indexed):
    at = start()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["변환", "질문하기", "승인 대기", "변환 기록"]
    assert "chunk 18개" in html_bodies(at)  # 상단 헤더에 색인 상태
    assert not at.sidebar  # 사이드바는 쓰지 않는다


def test_changed_guide_blocks_tabs_and_reindex_reopens(indexed):
    edit_guide(indexed, "| `actions/setup-go@v5` |", "| `actions/setup-go@v6` |")
    at = start()

    assert "가이드가 변경되었습니다" in at.warning[0].value
    assert not at.tabs  # 모든 탭을 막음
    at = at.button(key="reindex_button").click().run()

    assert not at.exception
    assert [t.label for t in at.tabs] == ["변환", "질문하기", "승인 대기", "변환 기록"]
    report = at.success[0].value
    assert "chunk 18개" in report and "Action 18개" in report
    assert "추가 `actions/setup-go@v6`" in report and "삭제 `actions/setup-go@v5`" in report
    assert any("직접 커밋" in i.value for i in at.info)


def test_broken_table_keeps_allowlist_and_shows_location(indexed):
    allowlist = indexed / "data" / "actions_allowlist.yaml"
    before = allowlist.read_bytes()
    edit_guide(indexed, "| `actions/setup-go@v5` |", "| `actions/setup-go` |")
    at = start().button(key="reindex_button").click().run()

    assert not at.exception
    assert f"{GUIDE}:" in at.error[0].value  # 오류 위치
    assert allowlist.read_bytes() == before  # 기존 allowlist 유지
    assert not at.tabs


def test_running_index_blocks_tabs(indexed):
    from j2a.rag.lock import index_lock

    with index_lock(indexed / "chroma"):
        at = start()
    assert "색인하는 중" in at.info[0].value
    assert not at.tabs


# --- UI와 CLI 결과 동일 (T30, SERVICE.md 13절 2단계) ---------------------------


@pytest.fixture
def same_graph_for_cli_and_ui(ui_env, monkeypatch):
    """CLI와 UI가 같은 가짜 변환 그래프를 받게 한다. 부를 때마다 새 가짜 모델을 만든다."""
    import j2a.cli as cli

    real_build_graph = builder_mod.build_graph
    monkeypatch.setattr(validator_mod, "validate_workflow", lambda y: [])
    monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])

    def fresh_graph(**kw):
        agent = build_converter(
            model=fake_agent_model([result_msg()]), tools=[search_internal_guide]
        )
        return real_build_graph(converter_agent=agent, **kw)

    monkeypatch.setattr(builder_mod, "build_graph", fresh_graph)
    monkeypatch.setattr(cli, "build_graph", fresh_graph)
    monkeypatch.setattr(cli, "load_settings", lambda: OkSettings())
    monkeypatch.setattr(cli, "ensure_index_current", lambda persist_dir: None)


def test_ui_and_cli_give_same_conversion(same_graph_for_cli_and_ui, tmp_path):
    from typer.testing import CliRunner

    from j2a.cli import app

    jenkinsfile = tmp_path / "Jenkinsfile"
    jenkinsfile.write_text(JENKINSFILE_MIN, encoding="utf-8")
    out = tmp_path / "ci.yml"
    result = CliRunner().invoke(app, ["convert", str(jenkinsfile), "-o", str(out)])
    assert result.exit_code == 0, result.output

    at = convert(start(), JENKINSFILE_MIN)
    ui = at.session_state["convert"]

    assert ui["yaml"] == out.read_text(encoding="utf-8")
    assert ui["report"] + "\n" == (tmp_path / "ci.report.md").read_text(encoding="utf-8")


def test_ui_and_cli_give_same_answer(ask_env, monkeypatch):
    from typer.testing import CliRunner

    import j2a.cli as cli
    from j2a.cli import app

    ask_env(guard_decision())
    monkeypatch.setattr(cli, "build_graph", builder_mod.build_graph)
    monkeypatch.setattr(cli, "load_settings", lambda: OkSettings())
    monkeypatch.setattr(cli, "ensure_index_current", lambda persist_dir: None)

    question = "withCredentials는 Actions에서 어떻게 써?"
    cli_out = CliRunner().invoke(app, ["ask", question]).output
    at = ask(start(), question)
    message = at.session_state["chat"][-1]

    assert cli_out.startswith(message["content"])
    assert cli_out.rstrip().endswith("\n".join(f"- {s}" for s in message["sources"]))


# --- 입력 방식·고급 기능 -----------------------------------------------------


def uploader_labels(at: AppTest) -> list[str]:
    return [u.proto.label for u in at.get("file_uploader")]


def test_paste_is_default_and_upload_radio_shows_uploader(ui_env):
    at = start()
    assert at.radio(key="jenkinsfile_mode").value == "붙여넣기"
    assert "Jenkinsfile 업로드" not in uploader_labels(at)

    at = at.radio(key="jenkinsfile_mode").set_value("업로드").run()
    assert "Jenkinsfile 업로드" in uploader_labels(at)
    assert not [t for t in at.text_area if t.key == "jenkinsfile_text"]


def test_shared_library_is_in_collapsed_advanced_section(ui_env):
    at = start()
    advanced = next(e for e in at.expander if e.label == "고급 기능")
    assert not advanced.proto.expanded  # 기본으로 접혀 있음
    labels = [u.proto.label for u in advanced.get("file_uploader")]
    assert any("Shared Library" in label for label in labels)


# --- 변환 기록 탭 -------------------------------------------------------------


def test_conversion_is_saved_and_shown_in_history(ui_env, isolated_history):
    ui_env([[]])
    at = convert(start(), JENKINSFILE_MIN + f"\n// token {FAKE_TOKEN}\n")

    files = list(isolated_history.glob("*.json"))
    assert len(files) == 1
    assert FAKE_TOKEN not in files[0].read_text(encoding="utf-8")  # 마스킹한 뒤 저장

    labels = [o for o in at.selectbox(key="history_select").options]
    assert len(labels) == 1 and "붙여넣기" in labels[0] and "통과" in labels[0]
    bodies = html_bodies(at)
    assert bodies.count(f'<span class="cite">{GUIDE}:239</span>') == 2  # 변환 탭과 기록 탭
    assert FAKE_TOKEN not in all_text(at)


def test_history_tab_empty(ui_env):
    at = start()
    assert any("변환 기록이 없습니다" in i.value for i in at.info)


# --- LLM으로 생성 (T41a) ------------------------------------------------------


@pytest.fixture
def gen_model(monkeypatch):
    """생성 LLM을 가짜로 바꾼다. 돌려줄 Jenkinsfile을 넣는 함수를 돌려준다."""
    from fakes import FakeGuardModel

    import j2a.sample_gen as sample_gen_mod

    holder = {}

    def use(text: str, notes: str = "빌드와 테스트를 넣었습니다."):
        model = FakeGuardModel(sample_gen_mod.GeneratedJenkinsfile(jenkinsfile=text, notes=notes))
        monkeypatch.setattr(sample_gen_mod, "get_chat_model", lambda: model)
        holder["model"] = model
        return model

    return use


def open_generate(at: AppTest) -> AppTest:
    return at.radio(key="jenkinsfile_mode").set_value("LLM으로 생성").run()


def test_generate_mode_shows_description_options_and_request(ui_env):
    at = start()
    assert at.radio(key="jenkinsfile_mode").options == ["붙여넣기", "업로드", "LLM으로 생성"]
    at = open_generate(at)
    assert not at.exception
    assert "모의 프로젝트" in at.info[0].value and "테스트용 Jenkinsfile" in at.info[0].value
    pills = at.button_group(key="gen_features")
    assert len(pills.options) == 20
    assert at.text_area(key="gen_request")
    assert at.text_area(key="gen_text").value in ("", None)


def test_generate_fills_editor_and_convert_uses_it(ui_env, gen_model):
    model = gen_model(JENKINSFILE_MIN)
    converter = ui_env([[]])
    at = open_generate(start())
    at.button_group(key="gen_features").set_value(["when_branch", "docker_build"])
    at.text_area(key="gen_request").input(f"stage는 2개, 토큰 {FAKE_TOKEN}")
    at = at.button(key="gen_button").click().run()

    assert not at.exception
    assert at.text_area(key="gen_text").value.strip() == JENKINSFILE_MIN.strip()
    human = model.seen[0][1].content
    assert "when { branch" in human and "docker build" in human and "stage는 2개" in human
    assert FAKE_TOKEN not in human  # 추가 요청은 마스킹한 뒤 LLM에 보낸다
    # 고른 항목이 결과에 없으면 경고만 한다
    assert any("Docker 이미지 빌드" in w.value for w in at.warning)

    at = at.button(key="convert_button").click().run()
    assert not at.exception
    assert "pipeline" in converter.seen[0][-1].content  # Converter가 생성 결과를 받았다
    assert at.session_state["convert"]["source_name"] == "LLM 생성"


def test_generate_bad_shape_shows_error_and_keeps_editor(ui_env, gen_model):
    gen_model("죄송하지만 시를 써 드릴게요.")
    at = open_generate(start())
    at = at.button(key="gen_button").click().run()
    assert not at.exception
    assert "Jenkinsfile 형태가 아닙니다" in at.error[0].value
    assert at.text_area(key="gen_text").value in ("", None)


def test_generated_secret_is_masked_on_screen(ui_env, gen_model):
    gen_model(JENKINSFILE_MIN.replace("make build", f"make build TOKEN={FAKE_TOKEN}"))
    at = open_generate(start())
    at = at.button(key="gen_button").click().run()
    assert FAKE_TOKEN not in at.text_area(key="gen_text").value
    assert FAKE_TOKEN not in all_text(at)

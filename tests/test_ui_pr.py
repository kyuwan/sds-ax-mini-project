"""UI 변환 탭의 PR 만들기 테스트 (T39). Streamlit `AppTest`로 실제 화면 스크립트를 돌린다.

변환 탭에서 변환한 뒤 같은 탭에서 PR을 시작한다. 다시 변환하지 않는다.

가짜 Converter·검증·GitHub MCP와 임시 SqliteSaver를 쓴다. 결정은 화면의 버튼으로만 넣는다.
승인 화면(`interrupt`)에서 실제로 멈춘 뒤 이어 가며, 승인을 건너뛰는 경로는 없다.
"""

import uuid
from pathlib import Path

import pytest
from fakes import FakeGitHub, fake_agent_model
from streamlit.testing.v1 import AppTest
from test_graph import search_internal_guide
from test_human_review import BRANCH, PATH, REQUEST_ID, YML, convert_reply

import j2a.graph.builder as builder_mod
from j2a.graph.agents.converter import build_converter
from j2a.graph.nodes import validator as validator_mod
from j2a.history import list_records
from j2a.tools.github_mcp import ALLOWED_GITHUB_TOOLS, PUBLISH_TOOLS, REVIEW_READ_TOOLS

APP = str(Path(__file__).parent.parent / "ui" / "app.py")
WRITES = ["create_branch", "create_or_update_file", "create_pull_request"]
PR_URL = "https://github.com/octo/app/pull/7"


class PRSettings:
    log_level = "INFO"
    chroma_persist_dir = "chroma"
    github_tools = ALLOWED_GITHUB_TOOLS

    def __init__(self, checkpoint_db: str):
        self.checkpoint_db = checkpoint_db

    def require(self, *groups):
        return None


@pytest.fixture
def pr_ui(monkeypatch, tmp_path):
    import j2a.config as config_mod
    import j2a.rag.manifest as manifest_mod

    settings = PRSettings(str(tmp_path / "checkpoints" / "j2a.sqlite"))
    monkeypatch.setattr(config_mod, "load_settings", lambda: settings)
    monkeypatch.setattr(manifest_mod, "ensure_index_current", lambda persist_dir: None)
    monkeypatch.setattr(builder_mod.uuid, "uuid4", lambda: uuid.UUID(REQUEST_ID))
    monkeypatch.setattr(validator_mod, "check_citations", lambda *a, **k: [])
    lint = {"errors": []}
    monkeypatch.setattr(validator_mod, "validate_workflow", lambda text: list(lint["errors"]))
    github = FakeGitHub()
    real_build_graph = builder_mod.build_graph
    model = fake_agent_model([convert_reply(YML)] * 6)  # 그래프끼리 같은 가짜 모델을 쓴다

    def build_graph(checkpointer=None):
        agent = build_converter(model=model, tools=[search_internal_guide])
        return real_build_graph(
            converter_agent=agent,
            checkpointer=checkpointer,
            github_review=github.client(REVIEW_READ_TOOLS),
            github_publish=github.client(PUBLISH_TOOLS),
        )

    monkeypatch.setattr(builder_mod, "build_graph", build_graph)
    return {"github": github, "lint": lint, "model": model}


def convert() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.text_area(key="jenkinsfile_text").input("pipeline { agent any }")
    return at.button(key="convert_button").click().run()


def start_review(reviewer: str = "kim", repo: str = "octo/app") -> AppTest:
    at = convert()
    at.text_input(key="pr_reviewer").input(reviewer)
    at.text_input(key="pr_repo").input(repo)
    return at.button(key="pr_start").click().run()


def button(at: AppTest, prefix: str):
    return next(b for b in at.button if b.key and b.key.startswith(prefix))


def checkbox(at: AppTest, prefix: str):
    return next(c for c in at.checkbox if c.key and c.key.startswith(prefix))


def text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [s.value for s in at.success]
    parts += (
        [e.value for e in at.error] + [i.value for i in at.info] + [w.value for w in at.warning]
    )
    return "\n".join(parts)


def test_tabs_have_pending_tab_but_no_separate_pr_tab(pr_ui):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert [t.label for t in at.tabs] == ["변환", "질문하기", "승인 대기", "변환 기록"]


def test_pr_section_appears_after_passing_conversion(pr_ui):
    at = convert()
    assert not at.exception
    assert "이 결과로 PR 만들기" in [h.value for h in at.subheader]
    assert pr_ui["github"].names == []  # PR을 시작하기 전에는 GitHub를 부르지 않음


def test_failed_conversion_has_no_pr_section(pr_ui):
    pr_ui["lint"]["errors"] = ["1:1: 일부러 낸 오류"]
    at = convert()
    assert not at.exception
    assert not [b for b in at.button if b.key == "pr_start"]


def test_review_starts_without_converting_again(pr_ui):
    at = convert()
    calls = len(pr_ui["model"].seen)
    at.text_input(key="pr_reviewer").input("kim")
    at.text_input(key="pr_repo").input("octo/app")
    at = at.button(key="pr_start").click().run()
    assert "승인 화면" in [h.value for h in at.subheader]
    assert len(pr_ui["model"].seen) == calls


def test_review_screen_shows_target_and_waits(pr_ui):
    at = start_review()
    assert not at.exception
    assert "승인 화면" in [h.value for h in at.subheader]
    assert BRANCH in text(at) and PATH in text(at)
    # 승인 화면에서 멈춰 있고 GitHub 쓰기는 없다
    assert not set(WRITES) & set(pr_ui["github"].names)
    assert not button(at, "pr_approve_").disabled


def test_approve_creates_pr_and_shows_link(pr_ui):
    at = start_review()
    at = button(at, "pr_approve_").click().run()
    assert not at.exception
    assert PR_URL in text(at)
    assert pr_ui["github"].names[-3:] == WRITES
    record = list_records()[0]
    assert record["pr"]["status"] == "created" and record["pr"]["reviewer"] == "kim"


def test_reject_needs_confirmation_and_writes_nothing(pr_ui):
    at = start_review()
    assert button(at, "pr_reject_").disabled  # 확인 체크 전에는 누를 수 없다
    at = checkbox(at, "pr_reject_confirm_").check().run()
    at = button(at, "pr_reject_").click().run()
    assert not at.exception
    assert "거부" in text(at) or "PR을 만들지" in text(at)
    assert not set(WRITES) & set(pr_ui["github"].names)


def test_decision_buttons_need_reviewer_name(pr_ui):
    at = start_review(reviewer="")
    assert button(at, "pr_approve_").disabled
    assert not set(WRITES) & set(pr_ui["github"].names)


def test_edited_yml_failing_check_blocks_approval(pr_ui):
    at = start_review()
    pr_ui["lint"]["errors"] = ["1:1: 일부러 낸 오류"]
    yml_box = next(t for t in at.text_area if t.key and t.key.startswith("pr_edit_yaml_"))
    yml_box.input(YML + "      - run: make test\n")
    at = button(at, "FormSubmitter:pr_edit_form_").click().run()
    assert not at.exception
    assert "수정 검증에 실패" in text(at)
    assert button(at, "pr_approve_").disabled
    assert not set(WRITES) & set(pr_ui["github"].names)


def test_overwrite_needs_checkbox(pr_ui):
    pr_ui["github"].files[("main", PATH)] = "b" * 40
    at = start_review()
    assert "덮어씁니다" in text(at)
    assert button(at, "pr_approve_").disabled
    at = checkbox(at, "pr_overwrite_").check().run()
    at = button(at, "pr_approve_").click().run()
    assert PR_URL in text(at)


def test_invalid_repo_is_refused(pr_ui):
    at = start_review(repo="not-a-repo")
    assert "owner/repo" in text(at)
    assert pr_ui["github"].names == []


# --- 승인 대기 탭 (T40) ---------------------------------------------------------
# 변환 탭에서 승인 화면까지 간 뒤, 새 AppTest(새 세션 = 브라우저 새로 고침)로 이어 간다.


def leave_waiting() -> None:
    """변환 탭에서 PR을 시작해 승인 화면에서 멈춘 채 둔다."""
    at = start_review()
    assert "승인 화면" in [h.value for h in at.subheader]


def open_pending(reviewer: str = "lee") -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30).run()  # 새로 고침: 세션 상태가 비어 있다
    assert "pr" not in at.session_state
    at = at.selectbox(key="pending_select").select(REQUEST_ID).run()
    at.text_input(key="pending_reviewer").input(reviewer)
    return at.run()


def test_pending_tab_empty(pr_ui):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    box = at.selectbox(key="pending_select")
    assert box.options == [] and box.disabled


def test_pending_request_survives_refresh_and_is_approved(pr_ui):
    leave_waiting()
    at = AppTest.from_file(APP, default_timeout=30).run()
    box = at.selectbox(key="pending_select")
    assert box.value is None  # 고르기 전에는 승인 화면을 열지 않는다
    assert (
        len(box.options) == 1 and REQUEST_ID[:8] in box.options[0] and "octo/app" in box.options[0]
    )

    at = open_pending()
    assert not at.exception
    assert BRANCH in text(at) and PATH in text(at)
    assert not set(WRITES) & set(pr_ui["github"].names)  # 고르기만 해서는 쓰지 않는다

    at = button(at, "pending_pr_approve_").click().run()
    assert not at.exception
    assert PR_URL in text(at)
    assert pr_ui["github"].names[-3:] == WRITES
    record = list_records()[0]
    assert record["pr"]["status"] == "created" and record["pr"]["reviewer"] == "lee"
    assert record["source_name"] == f"resume {REQUEST_ID[:8]}"
    # 처리한 요청은 목록에서 빠진다
    assert at.selectbox(key="pending_select").options == []


def test_pending_reject_writes_nothing(pr_ui):
    leave_waiting()
    at = open_pending()
    at = checkbox(at, "pending_pr_reject_confirm_").check().run()
    at = button(at, "pending_pr_reject_").click().run()
    assert not at.exception
    assert "거부" in text(at) or "PR을 만들지" in text(at)
    assert not set(WRITES) & set(pr_ui["github"].names)
    assert at.selectbox(key="pending_select").options == []


def test_pending_edit_returns_to_review(pr_ui):
    leave_waiting()
    at = open_pending()
    pr_ui["lint"]["errors"] = ["1:1: 일부러 낸 오류"]
    yml_box = next(t for t in at.text_area if t.key and t.key.startswith("pending_pr_edit_yaml_"))
    yml_box.input(YML + "      - run: make test\n")
    at = button(at, "FormSubmitter:pending_pr_edit_form_").click().run()
    assert not at.exception
    assert "수정 검증에 실패" in text(at)
    assert button(at, "pending_pr_approve_").disabled
    assert not set(WRITES) & set(pr_ui["github"].names)


def test_decision_on_request_handled_elsewhere_is_refused(pr_ui):
    convert_session = start_review()  # 변환 탭에 승인 화면을 띄워 둔 세션
    at = open_pending()  # 다른 세션(새로 고침한 창)에서 먼저 승인
    at = button(at, "pending_pr_approve_").click().run()
    assert PR_URL in text(at)
    writes = pr_ui["github"].names.count("create_pull_request")

    convert_session = button(convert_session, "pr_approve_").click().run()
    assert not convert_session.exception
    assert "이미 처리된 요청" in text(convert_session)
    assert pr_ui["github"].names.count("create_pull_request") == writes  # 두 번 만들지 않음


def test_pending_tab_needs_github_settings(pr_ui, monkeypatch):
    from j2a.config import ConfigError

    def require(*groups):
        if "github" in groups:
            raise ConfigError("GITHUB_PERSONAL_ACCESS_TOKEN이 없습니다.")

    monkeypatch.setattr(PRSettings, "require", lambda self, *g: require(*g))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "GITHUB_PERSONAL_ACCESS_TOKEN" in text(at)
    assert not [s for s in at.selectbox if s.key == "pending_select"]

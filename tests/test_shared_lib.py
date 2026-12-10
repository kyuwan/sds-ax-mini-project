"""Shared Library `--lib` 테스트 (T21): 읽기, 인용 검사, Converter 요청, 그래프, CLI."""

import json
from pathlib import Path

import pytest
from fakes import fake_agent_model
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from typer.testing import CliRunner

from j2a import shared_lib as shared_lib_mod
from j2a.citation import check_citations
from j2a.graph.agents.converter import NO_SHARED_LIB, build_converter, build_request
from j2a.graph.builder import build_graph, run_conversion
from j2a.graph.nodes import validator as validator_mod
from j2a.graph.state import Citation, ConvertResult
from j2a.shared_lib import SharedLibError, load_shared_lib

ROOT = Path(__file__).parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
LIB_DIR = FIXTURES / "shared-lib"
JENKINSFILE_SL = (FIXTURES / "Jenkinsfile.sl").read_text(encoding="utf-8")
GUIDE = "data/guide/jenkins-to-actions.md"
GUIDE_LINES = (ROOT / GUIDE).read_text(encoding="utf-8").splitlines()
BUILD_APP = "vars/buildApp.groovy"
LIB = load_shared_lib(LIB_DIR)
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5


def _sl_line(text: str) -> int:
    return next(n for n, line in enumerate(LIB[BUILD_APP].splitlines(), 1) if text in line)


def _guide_line(text: str) -> int:
    return next(n for n, line in enumerate(GUIDE_LINES, 1) if text in line)


PUBLISH_LINE = _sl_line("./gradlew publish")
NAMING_RULE = f"{GUIDE}:{_guide_line('`credentialsId`를 대문자로 바꾸고')}"
YML = """\
jobs:
  build:
    steps:
      - run: ./gradlew publish
        env:
          UPLOAD_PASS: ${{ secrets.ARTIFACT_UPLOAD_PASSWORD }}
"""


def result(*citations: tuple[str, str, str], yml: str = YML) -> ConvertResult:
    return ConvertResult(
        workflow_yaml=yml,
        citations=[Citation(yaml_path=p, value=v, source=s) for p, v, s in citations],
        todos=[],
        unconverted=[],
        secrets_to_register=["ARTIFACT_UPLOAD_PASSWORD"],
    )


RUN = ("jobs.build.steps[0].run", "./gradlew publish")
SECRET = ("jobs.build.steps[0].env.UPLOAD_PASS", "${{ secrets.ARTIFACT_UPLOAD_PASSWORD }}")


# --- 읽기 --------------------------------------------------------------------


def test_load_reads_only_groovy_under_vars_and_src():
    assert sorted(LIB) == ["src/org/example/Version.groovy", BUILD_APP]
    assert "./gradlew publish" in LIB[BUILD_APP]


def test_load_fails_without_groovy_files(tmp_path):
    (tmp_path / "vars").mkdir()
    (tmp_path / "vars" / "notes.txt").write_text("x", encoding="utf-8")
    with pytest.raises(SharedLibError, match=".groovy 파일이 없습니다"):
        load_shared_lib(tmp_path)


def test_load_fails_for_missing_dir(tmp_path):
    with pytest.raises(SharedLibError, match="디렉터리가 없습니다"):
        load_shared_lib(tmp_path / "nope")


def test_load_fails_over_size_limit(monkeypatch):
    monkeypatch.setattr(shared_lib_mod, "MAX_LIB_BYTES", 50)
    with pytest.raises(SharedLibError, match="넘습니다"):
        load_shared_lib(LIB_DIR)


def test_load_normalizes_crlf(tmp_path):
    (tmp_path / "vars").mkdir()
    (tmp_path / "vars" / "a.groovy").write_bytes(b"def call() {\r\n  sh 'x'\r\n}\r\n")
    assert load_shared_lib(tmp_path) == {"vars/a.groovy": "def call() {\n  sh 'x'\n}\n"}


# --- 인용 검사 -----------------------------------------------------------------


def test_sl_citation_passes():
    errors = check_citations(
        result((*RUN, f"{BUILD_APP}:{PUBLISH_LINE}"), (*SECRET, NAMING_RULE)),
        JENKINSFILE_SL,
        shared_lib=LIB,
    )
    assert errors == []


def test_sl_missing_line_fails():
    errors = check_citations(
        result((*RUN, f"{BUILD_APP}:999"), (*SECRET, NAMING_RULE)), JENKINSFILE_SL, shared_lib=LIB
    )
    assert any("없는 줄입니다" in e and BUILD_APP in e for e in errors)


def test_sl_citation_without_lib_is_unknown_file():
    errors = check_citations(
        result((*RUN, f"{BUILD_APP}:{PUBLISH_LINE}"), (*SECRET, NAMING_RULE)), JENKINSFILE_SL
    )
    assert any("인용할 수 없는 파일" in e for e in errors)
    # SL의 credentialsId가 없으니 secret 이름도 근거가 없다
    assert any("ARTIFACT_UPLOAD_PASSWORD" in e for e in errors)


def test_sl_line_without_value_fails_grounding():
    errors = check_citations(
        result((*RUN, f"{BUILD_APP}:1"), (*SECRET, NAMING_RULE)), JENKINSFILE_SL, shared_lib=LIB
    )
    assert any("근거가 없습니다" in e for e in errors)


# --- Converter 요청 ------------------------------------------------------------


def test_request_includes_numbered_sl_files():
    req = build_request(JENKINSFILE_SL, LIB)
    assert f"파일: {BUILD_APP}" in req
    assert f"{PUBLISH_LINE}:     sh './gradlew publish'" in req
    assert NO_SHARED_LIB not in req


def test_request_without_lib_says_so():
    assert NO_SHARED_LIB in build_request(JENKINSFILE_SL)


# --- 그래프 ---------------------------------------------------------------------


@tool
def search_internal_guide(query: str) -> str:
    """가짜 가이드 검색."""
    return "가짜"


def sl_result_msg() -> AIMessage:
    data = result((*RUN, f"{BUILD_APP}:{PUBLISH_LINE}"), (*SECRET, NAMING_RULE)).model_dump()
    return AIMessage(content=json.dumps(data, ensure_ascii=False))


def test_graph_converts_with_sl_citation(monkeypatch):
    """(T21 확인) SL을 쓰는 Jenkinsfile 변환 결과의 인용에 `vars/…:N`이 있고 검사를 통과한다."""
    monkeypatch.setattr(validator_mod, "validate_workflow", lambda y: [])
    lib = dict(LIB)
    lib[BUILD_APP] = lib[BUILD_APP].replace("make build", f"make build TOKEN={FAKE_TOKEN}")
    model = fake_agent_model([sl_result_msg()])
    graph = build_graph(converter_agent=build_converter(model=model, tools=[search_internal_guide]))

    final = run_conversion(JENKINSFILE_SL, graph=graph, shared_lib=lib)

    assert final["validation_errors"] == []
    assert any(c.source.startswith("vars/") for c in final["result"].citations)
    # SL 텍스트도 진입 노드에서 마스킹되어 모델에 나간다
    sent = "\n".join(str(m.content) for m in model.seen[0])
    assert FAKE_TOKEN not in sent
    assert FAKE_TOKEN not in final["shared_lib"][BUILD_APP]
    assert f"파일: {BUILD_APP}" in sent


# --- CLI ----------------------------------------------------------------------


class OkSettings:
    log_level = "INFO"
    chroma_persist_dir = "chroma"

    def require(self, *groups):
        return None


def test_cli_passes_lib_to_conversion(monkeypatch):
    import j2a.cli as cli

    seen = {}

    def fake_run(jenkinsfile, graph=None, request_id=None, shared_lib=None):
        seen["lib"] = shared_lib
        raise SystemExit(0)

    monkeypatch.setattr(cli, "load_settings", lambda: OkSettings())
    monkeypatch.setattr(cli, "ensure_index_current", lambda persist_dir: None)
    monkeypatch.setattr(cli, "build_graph", lambda: None)
    monkeypatch.setattr(cli, "run_conversion", fake_run)

    args = ["convert", str(FIXTURES / "Jenkinsfile.sl"), "--lib", str(LIB_DIR)]
    CliRunner().invoke(cli.app, args)

    assert sorted(seen["lib"]) == sorted(LIB)


def test_cli_fails_for_empty_lib(monkeypatch, tmp_path):
    import j2a.cli as cli

    monkeypatch.setattr(cli, "load_settings", lambda: OkSettings())
    monkeypatch.setattr(cli, "ensure_index_current", lambda persist_dir: None)
    out = CliRunner().invoke(
        cli.app, ["convert", str(FIXTURES / "Jenkinsfile.sl"), "--lib", str(tmp_path)]
    )
    assert out.exit_code == 1
    assert ".groovy 파일이 없습니다" in out.output


# --- UI zip 업로드 (T28) -------------------------------------------------------


def make_zip(files: dict[str, bytes]) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def zip_of_lib_dir(prefix: str = "") -> bytes:
    return make_zip(
        {
            prefix + p.relative_to(LIB_DIR).as_posix(): p.read_bytes()
            for p in LIB_DIR.rglob("*")
            if p.is_file()
        }
    )


@pytest.mark.parametrize("prefix", ["", "my-lib/"])
def test_zip_matches_directory_keys(prefix):
    assert shared_lib_mod.load_shared_lib_zip(zip_of_lib_dir(prefix)) == LIB


def test_zip_ignores_parent_paths_and_other_files():
    data = make_zip({"../vars/evil.groovy": b"x", "vars/readme.txt": b"x", "a.groovy": b"x"})
    with pytest.raises(SharedLibError, match="groovy"):
        shared_lib_mod.load_shared_lib_zip(data)


def test_zip_fails_for_non_zip():
    with pytest.raises(SharedLibError, match="zip"):
        shared_lib_mod.load_shared_lib_zip(b"not a zip")


def test_zip_fails_over_size_limit(monkeypatch):
    monkeypatch.setattr(shared_lib_mod, "MAX_LIB_BYTES", 10)
    with pytest.raises(SharedLibError, match="KB"):
        shared_lib_mod.load_shared_lib_zip(zip_of_lib_dir())

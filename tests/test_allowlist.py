"""rag/allowlist.py 테스트."""

import hashlib
from pathlib import Path

import pytest

from j2a.rag.allowlist import (
    AllowlistError,
    build_allowlist,
    extract_actions,
    file_sha256,
    load_allowlist,
    write_allowlist,
)

ROOT = Path(__file__).parent.parent
GUIDE_DIR = ROOT / "data" / "guide"
GUIDE = GUIDE_DIR / "jenkins-to-actions.md"
COMMITTED = ROOT / "data" / "actions_allowlist.yaml"

INNER = """\
## 6. 사용 가능한 Action: 사내 inner-actions

| `uses` | 용도 | 필요한 secret |
|---|---|---|
| `inner-actions/setup-mirror@v1` | 미러 설정 | 없음 |
| `inner-actions/blackduck-scan@v2` | 스캔 | `BLACKDUCK_TOKEN` |
"""

PUBLIC = """\
## 7. 사용 가능한 Action: 공개 Action

| `uses` | 용도 | 비고 |
|---|---|---|
| `actions/checkout@v4` | 체크아웃 | |
"""


def _guide(tmp_path: Path, inner: str = INNER, public: str = PUBLIC) -> Path:
    guide_dir = tmp_path / "guide"
    guide_dir.mkdir()
    text = f"# 가이드\n\n## 1. 규칙\n\n본문\n\n{inner}\n{public}\n## 8. 다음 절\n"
    (guide_dir / "g.md").write_text(text, encoding="utf-8", newline="\n")
    return guide_dir


def _with_row(row: str) -> str:
    return INNER + row + "\n"


# --- 실제 가이드 ---


def test_guide_has_18_uses():
    entries = extract_actions(GUIDE_DIR, ROOT)
    uses = [e.uses for e in entries]
    assert len(uses) == 18
    assert sum(u.startswith("inner-actions/") for u in uses) == 9
    assert sum(u.startswith("actions/") for u in uses) == 9
    assert "actions/upload-artifact@v3" in uses


def test_source_line_contains_uses():
    lines = GUIDE.read_text(encoding="utf-8").splitlines()
    for e in extract_actions(GUIDE_DIR, ROOT):
        file, line = e.source.rsplit(":", 1)
        assert file == "data/guide/jenkins-to-actions.md"
        assert f"`{e.uses}`" in lines[int(line) - 1]


def test_hash_matches_guide_file():
    data = build_allowlist(GUIDE_DIR, ROOT)
    assert list(data)[0] == "guide_sha256"
    expected = hashlib.sha256(GUIDE.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert data["guide_sha256"] == {"data/guide/jenkins-to-actions.md": expected}


def test_hash_ignores_crlf(tmp_path: Path):
    lf, crlf = tmp_path / "lf.md", tmp_path / "crlf.md"
    lf.write_bytes(b"a\nb\n")
    crlf.write_bytes(b"a\r\nb\r\n")
    assert file_sha256(lf) == file_sha256(crlf)


def test_committed_allowlist_is_up_to_date():
    # 생성물이 가이드와 어긋나면 `j2a index`(T15 전에는 write_allowlist)를 다시 돌려야 한다.
    assert load_allowlist(COMMITTED) == build_allowlist(GUIDE_DIR, ROOT)


# --- 생성과 왕복 ---


def test_write_then_load_roundtrip(tmp_path: Path):
    guide_dir = _guide(tmp_path)
    out = tmp_path / "out" / "actions_allowlist.yaml"
    data = write_allowlist(out, guide_dir, tmp_path)
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# 자동 생성 파일")
    assert text.splitlines()[1] == "guide_sha256:"
    assert load_allowlist(out) == data
    assert [a["uses"] for a in data["actions"]] == [
        "inner-actions/setup-mirror@v1",
        "inner-actions/blackduck-scan@v2",
        "actions/checkout@v4",
    ]
    assert data["actions"][1]["columns"] == {"용도": "스캔", "필요한 secret": "`BLACKDUCK_TOKEN`"}
    assert data["actions"][0]["source"] == "guide/g.md:11"


def test_hash_changes_when_guide_changes(tmp_path: Path):
    guide_dir = _guide(tmp_path)
    before = build_allowlist(guide_dir, tmp_path)["guide_sha256"]
    md = guide_dir / "g.md"
    md.write_text(md.read_text(encoding="utf-8") + "추가\n", encoding="utf-8")
    assert build_allowlist(guide_dir, tmp_path)["guide_sha256"] != before


def test_failed_build_keeps_existing_file(tmp_path: Path):
    out = tmp_path / "actions_allowlist.yaml"
    out.write_text("old\n", encoding="utf-8")
    guide_dir = _guide(tmp_path, inner=_with_row("| `a/b` | 태그 없음 | 없음 |"))
    with pytest.raises(AllowlistError):
        write_allowlist(out, guide_dir, tmp_path)
    assert out.read_text(encoding="utf-8") == "old\n"


# --- ref 규칙 ---


@pytest.mark.parametrize(
    "uses",
    ["a/b@v1", "a/b@v1.2", "a/b@v1.2.3", "a/b@4", "a/b@main", "a/b@sds", "a/b/sub/dir@v2"],
)
def test_allowed_refs(tmp_path: Path, uses: str):
    guide_dir = _guide(tmp_path, inner=_with_row(f"| `{uses}` | 용도 | 없음 |"))
    assert uses in [e.uses for e in extract_actions(guide_dir, tmp_path)]


@pytest.mark.parametrize(
    "uses",
    [
        "a/b",  # @ 없음
        "a/b@",  # ref 비어 있음
        "a/b@abc1234",  # 짧은 SHA (7자리)
        "a/b@" + "0123456789abcdef0123456789abcdef01234567",  # 전체 SHA (40자리)
        "checkout@v4",  # owner/repo 형식 아님
    ],
)
def test_rejected_refs(tmp_path: Path, uses: str):
    guide_dir = _guide(tmp_path, inner=_with_row(f"| `{uses}` | 용도 | 없음 |"))
    with pytest.raises(AllowlistError, match="guide/g.md:"):
        extract_actions(guide_dir, tmp_path)


# --- 깨진 표 ---


def test_column_count_mismatch_fails(tmp_path: Path):
    guide_dir = _guide(tmp_path, inner=_with_row("| `a/b@v1` | 열이 모자람 |"))
    with pytest.raises(AllowlistError, match="열 개수"):
        extract_actions(guide_dir, tmp_path)


def test_missing_separator_fails(tmp_path: Path):
    inner = INNER.replace("|---|---|---|\n", "")
    with pytest.raises(AllowlistError, match="구분 행"):
        extract_actions(_guide(tmp_path, inner=inner), tmp_path)


def test_uses_without_backticks_fails(tmp_path: Path):
    guide_dir = _guide(tmp_path, inner=_with_row("| a/b@v1 | 용도 | 없음 |"))
    with pytest.raises(AllowlistError, match="백틱"):
        extract_actions(guide_dir, tmp_path)


def test_duplicate_uses_fails(tmp_path: Path):
    guide_dir = _guide(
        tmp_path, inner=_with_row("| `inner-actions/setup-mirror@v1` | 중복 | 없음 |")
    )
    with pytest.raises(AllowlistError, match="중복"):
        extract_actions(guide_dir, tmp_path)


def test_empty_table_fails(tmp_path: Path):
    inner = INNER.split("| `inner-actions/setup-mirror")[0]
    with pytest.raises(AllowlistError, match="행이 없습니다"):
        extract_actions(_guide(tmp_path, inner=inner), tmp_path)


def test_missing_section_fails(tmp_path: Path):
    with pytest.raises(AllowlistError, match="섹션이 2개"):
        extract_actions(_guide(tmp_path, public=""), tmp_path)


def test_section_without_uses_table_fails(tmp_path: Path):
    public = "## 7. 사용 가능한 Action: 공개 Action\n\n표가 없습니다.\n"
    with pytest.raises(AllowlistError, match="표가 하나여야"):
        extract_actions(_guide(tmp_path, public=public), tmp_path)

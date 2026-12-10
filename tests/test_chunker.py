"""rag/chunker.py 테스트."""

import re
from pathlib import Path

from j2a.rag.chunker import chunk_file, chunk_markdown

ROOT = Path(__file__).parent.parent
GUIDE = ROOT / "data" / "guide" / "jenkins-to-actions.md"


def _guide_lines() -> list[str]:
    return GUIDE.read_text(encoding="utf-8").splitlines()


# --- 실제 가이드 ---


def test_guide_has_16_chunks():
    assert len(chunk_file(GUIDE, ROOT)) == 16


def test_start_lines_match_grep():
    # `grep -n '^## '`와 같은 기준
    expected = [i for i, line in enumerate(_guide_lines(), 1) if re.match(r"^## ", line)]
    assert [c.start_line for c in chunk_file(GUIDE, ROOT)] == expected


def test_chunk_text_matches_source_lines():
    lines = _guide_lines()
    for c in chunk_file(GUIDE, ROOT):
        assert c.text == "\n".join(lines[c.start_line - 1 : c.end_line])
        assert lines[c.start_line - 1] == f"## {c.title}"


def test_chunks_do_not_overlap():
    chunks = chunk_file(GUIDE, ROOT)
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        assert prev.start_line <= prev.end_line < nxt.start_line


def test_guide_source_and_header_path():
    chunks = chunk_file(GUIDE, ROOT)
    assert {c.source for c in chunks} == {"data/guide/jenkins-to-actions.md"}
    assert (
        chunks[0].header_path == "사내 Jenkins → GitHub Actions 전환 가이드 > 1. 가이드 사용 규칙"
    )


def test_metadata_is_flat_scalars():
    meta = chunk_file(GUIDE, ROOT)[0].metadata()
    assert set(meta) == {"source", "start_line", "end_line", "title", "header_path"}
    assert all(isinstance(v, str | int) for v in meta.values())


# --- 작은 md ---

SAMPLE = """# 제목

프리앰블

## A 섹션
본문 A
### A-1
하위 본문

## B 섹션
```yaml
## 코드 안 주석
```
본문 B


"""


def test_preamble_excluded_and_h3_included():
    chunks = chunk_markdown(SAMPLE, "x.md")
    assert [c.title for c in chunks] == ["A 섹션", "B 섹션"]
    assert "### A-1" in chunks[0].text
    assert "프리앰블" not in chunks[0].text


def test_header_path():
    assert chunk_markdown(SAMPLE, "x.md")[1].header_path == "제목 > B 섹션"


def test_hash_inside_code_block_is_not_header():
    chunks = chunk_markdown(SAMPLE, "x.md")
    assert len(chunks) == 2
    assert "## 코드 안 주석" in chunks[1].text


def test_trailing_blank_lines_trimmed():
    a, b = chunk_markdown(SAMPLE, "x.md")
    assert (a.start_line, a.end_line) == (5, 8)
    assert (b.start_line, b.end_line) == (10, 14)


def test_no_h1_uses_title_only():
    (c,) = chunk_markdown("## 하나\n내용", "x.md")
    assert c.header_path == "하나"


def test_no_h2_returns_empty():
    assert chunk_markdown("# 제목\n본문만", "x.md") == []

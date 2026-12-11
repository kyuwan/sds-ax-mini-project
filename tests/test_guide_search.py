"""tools/guide_search.py 테스트. 키워드 가짜 임베딩과 임시 Chroma를 쓴다."""

import math
from pathlib import Path

import pytest
from langchain_core.embeddings import Embeddings

from j2a.rag.chunker import Chunk
from j2a.rag.index import build_index, load_chunks, open_index
from j2a.tools.guide_search import (
    GuideHit,
    GuideIndexMissing,
    format_hits,
    make_guide_search_tool,
    search_guide,
)

ROOT = Path(__file__).parent.parent
GUIDE_LINES = (ROOT / "data" / "guide" / "jenkins-to-actions.md").read_text("utf-8").splitlines()
SECTION_11 = next(n for n, line in enumerate(GUIDE_LINES, 1) if line.startswith("## 11."))
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5

VOCAB = ["withcredentials", "runner", "black duck", "트리거", "미러", "알림", "action"]


class KeywordEmbeddings(Embeddings):
    """단어 목록의 등장 횟수를 벡터로 쓰는 가짜 임베딩. 받은 쿼리를 기록한다."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    def _vec(self, text: str) -> list[float]:
        low = text.lower()
        v = [float(low.count(w)) for w in VOCAB] + [0.01]
        norm = math.sqrt(sum(x * x for x in v))
        return [x / norm for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        return self._vec(text)


@pytest.fixture
def emb():
    return KeywordEmbeddings()


@pytest.fixture
def store(emb, tmp_path):
    persist = str(tmp_path / "chroma")
    build_index(load_chunks(ROOT / "data" / "guide", ROOT), emb, persist)
    return open_index(emb, persist)


def test_withcredentials_top_hit_is_section_11(store):
    hits = search_guide("withCredentials", store)
    assert hits[0].start_line == SECTION_11
    assert hits[0].title.startswith("11.")


def test_tool_name_and_args(store):
    t = make_guide_search_tool(store)
    assert t.name == "search_internal_guide"
    assert set(t.args) == {"query"}


def test_tool_output_has_location_title_and_line_numbers(store):
    out = make_guide_search_tool(store).invoke({"query": "withCredentials"})
    assert f"data/guide/jenkins-to-actions.md:{SECTION_11}-" in out
    assert "11. 자격 증명" in out
    n = SECTION_11 + 17
    line = next(line for line in out.splitlines() if line.startswith(f"{n}: "))
    assert line == f"{n}: {GUIDE_LINES[n - 1]}"


def test_query_is_masked_before_embedding(store, emb):
    search_guide(f"withCredentials {FAKE_TOKEN}", store)
    assert emb.queries
    assert FAKE_TOKEN not in emb.queries[-1]
    assert "***" in emb.queries[-1]


def test_result_is_masked():
    hit = GuideHit("x.md", 1, 1, "제목", "제목", f"token = {FAKE_TOKEN}")
    out = format_hits([hit])
    assert FAKE_TOKEN not in out
    assert "***" in out


def test_no_hits_message():
    assert format_hits([]) == "관련 가이드 내용을 찾지 못했습니다."


def test_empty_index_raises(emb, tmp_path):
    persist = str(tmp_path / "empty")
    build_index([], emb, persist)
    with pytest.raises(GuideIndexMissing):
        search_guide("withCredentials", open_index(emb, persist))


def test_chunk_text_line_numbers_start_at_start_line():
    chunk = Chunk("x.md", 10, 11, "A", "A", "## A\n본문")
    hit = GuideHit(**{k: getattr(chunk, k) for k in GuideHit.__dataclass_fields__})
    assert format_hits([hit]).splitlines()[2:] == ["10: ## A", "11: 본문"]


def test_tool_opens_default_store_once_under_concurrent_calls(monkeypatch, tmp_path):
    """동시에 여러 번 호출돼도 기본 색인은 한 번만 연다 (Chroma 동시 열기 오류 방지)."""
    import threading
    import time

    from j2a.tools import guide_search

    persist = str(tmp_path / "chroma")
    chunk = Chunk("data/guide/x.md", 1, 1, "t", "h", "withCredentials")
    build_index([chunk], KeywordEmbeddings(), persist)
    store = open_index(KeywordEmbeddings(), persist)
    opened = []

    def slow_open():
        opened.append(1)
        time.sleep(0.05)
        return store

    monkeypatch.setattr(guide_search, "_default_store", slow_open)
    search = make_guide_search_tool()
    threads = [
        threading.Thread(target=search.invoke, args=({"query": "withCredentials"},))
        for _ in range(5)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(opened) == 1

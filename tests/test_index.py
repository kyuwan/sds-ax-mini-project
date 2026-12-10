"""rag/index.py 테스트. 가짜 임베딩과 임시 Chroma 폴더를 쓴다."""

from pathlib import Path

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from j2a.rag.index import build_index, load_chunks, open_index

ROOT = Path(__file__).parent.parent


@pytest.fixture
def embeddings():
    return DeterministicFakeEmbedding(size=1024)


@pytest.fixture
def chunks():
    return load_chunks(ROOT / "data" / "guide", ROOT)


def test_load_chunks_reads_guide(chunks):
    assert len(chunks) == 16


def test_build_index_stores_16_docs_with_metadata(chunks, embeddings, tmp_path):
    persist = str(tmp_path / "chroma")
    assert build_index(chunks, embeddings, persist) == 16
    data = open_index(embeddings, persist).get(include=["metadatas"])
    assert len(data["ids"]) == 16
    meta = data["metadatas"][0]
    for key in ("source", "start_line", "end_line", "title", "header_path"):
        assert key in meta
    expected_ids = {f"{c.source}:{c.start_line}-{c.end_line}" for c in chunks}
    assert set(data["ids"]) == expected_ids


def test_rebuild_does_not_duplicate(chunks, embeddings, tmp_path):
    persist = str(tmp_path / "chroma")
    build_index(chunks, embeddings, persist)
    assert build_index(chunks, embeddings, persist) == 16


def test_rebuild_removes_deleted_sections(chunks, embeddings, tmp_path):
    persist = str(tmp_path / "chroma")
    build_index(chunks, embeddings, persist)
    assert build_index(chunks[:3], embeddings, persist) == 3

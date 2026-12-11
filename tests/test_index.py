"""rag/index.py 테스트. 가짜 임베딩과 임시 Chroma 폴더를 쓴다."""

from pathlib import Path

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from j2a.rag.allowlist import ALLOWLIST_PATH, AllowlistError, guide_hashes, load_allowlist
from j2a.rag.index import EmbeddingFailed, build_index, load_chunks, open_index, run_index
from j2a.rag.manifest import ensure_index_current, read_manifest

ROOT = Path(__file__).parent.parent


@pytest.fixture
def embeddings():
    return DeterministicFakeEmbedding(size=1024)


@pytest.fixture
def chunks():
    return load_chunks(ROOT / "data" / "guide", ROOT)


def test_load_chunks_reads_guide(chunks):
    assert len(chunks) == 18


def test_build_index_stores_18_docs_with_metadata(chunks, embeddings, tmp_path):
    persist = str(tmp_path / "chroma")
    assert build_index(chunks, embeddings, persist) == 18
    data = open_index(embeddings, persist).get(include=["metadatas"])
    assert len(data["ids"]) == 18
    meta = data["metadatas"][0]
    for key in ("source", "start_line", "end_line", "title", "header_path"):
        assert key in meta
    expected_ids = {f"{c.source}:{c.start_line}-{c.end_line}" for c in chunks}
    assert set(data["ids"]) == expected_ids


def test_rebuild_does_not_duplicate(chunks, embeddings, tmp_path):
    persist = str(tmp_path / "chroma")
    build_index(chunks, embeddings, persist)
    assert build_index(chunks, embeddings, persist) == 18


def test_rebuild_removes_deleted_sections(chunks, embeddings, tmp_path):
    persist = str(tmp_path / "chroma")
    build_index(chunks, embeddings, persist)
    assert build_index(chunks[:3], embeddings, persist) == 3


# --- run_index (색인 + allowlist + 매니페스트) ---------------------------------


BROKEN_ROW = "| `inner-actions/broken@v1` | 열이 모자람 |\n"
GUIDE_MD = Path("data/guide/jenkins-to-actions.md")


def _break_table():
    text = GUIDE_MD.read_text(encoding="utf-8")
    anchor = "| `inner-actions/ssh-agent@v1`"
    GUIDE_MD.write_text(text.replace(anchor, BROKEN_ROW + anchor, 1), encoding="utf-8")


class FailingEmbeddings(DeterministicFakeEmbedding):
    def embed_documents(self, texts):
        raise RuntimeError("임베딩 실패")


class CountingEmbeddings(DeterministicFakeEmbedding):
    calls: int = 0

    def embed_documents(self, texts):
        self.calls += 1
        return super().embed_documents(texts)


def test_run_index_writes_all_three(workspace, embeddings):
    persist = workspace / "chroma"
    report = run_index(embeddings, str(persist))

    assert (report.files, report.chunks, report.actions) == (1, 18, 18)
    assert report.added_uses == [] and report.removed_uses == []
    assert open_index(embeddings, str(persist))._collection.count() == 18
    manifest = read_manifest(persist)
    assert manifest["guide_sha256"] == guide_hashes()
    assert load_allowlist()["guide_sha256"] == manifest["guide_sha256"]
    ensure_index_current(persist)


def test_run_index_reports_allowlist_changes(workspace, embeddings):
    text = GUIDE_MD.read_text(encoding="utf-8")
    text = text.replace("| `actions/setup-go@v5` |", "| `actions/setup-go@v6` |", 1)
    GUIDE_MD.write_text(text, encoding="utf-8")

    report = run_index(embeddings, str(workspace / "chroma"))

    assert report.added_uses == ["actions/setup-go@v6"]
    assert report.removed_uses == ["actions/setup-go@v5"]


def test_run_index_without_previous_allowlist(workspace, embeddings):
    ALLOWLIST_PATH.unlink()
    report = run_index(embeddings, str(workspace / "chroma"))
    assert len(report.added_uses) == 18


def test_broken_table_keeps_allowlist_and_skips_embedding(workspace):
    persist = workspace / "chroma"
    embeddings = CountingEmbeddings(size=8)
    run_index(embeddings, str(persist))
    before = ALLOWLIST_PATH.read_bytes()
    manifest = read_manifest(persist)
    calls = embeddings.calls
    _break_table()

    with pytest.raises(AllowlistError, match="열 개수"):
        run_index(embeddings, str(persist))

    assert ALLOWLIST_PATH.read_bytes() == before
    assert read_manifest(persist) == manifest  # 기존 매니페스트 유지 (3.5절)
    assert open_index(embeddings, str(persist))._collection.count() == 18
    assert embeddings.calls == calls  # 임베딩 전에 실패


def test_embedding_failure_keeps_existing_index(workspace, embeddings):
    """임베딩이 실패하면 기존 색인·allowlist·매니페스트를 그대로 둔다 (3.5절)."""
    persist = workspace / "chroma"
    run_index(embeddings, str(persist))
    manifest = read_manifest(persist)
    allowlist = ALLOWLIST_PATH.read_bytes()

    with pytest.raises(EmbeddingFailed, match="임베딩 실패"):
        run_index(FailingEmbeddings(size=1024), str(persist))

    assert read_manifest(persist) == manifest
    assert ALLOWLIST_PATH.read_bytes() == allowlist
    assert open_index(embeddings, str(persist))._collection.count() == 18
    ensure_index_current(persist)

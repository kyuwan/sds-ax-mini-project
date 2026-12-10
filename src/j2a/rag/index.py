"""가이드 chunk를 임베딩해 Chroma에 색인한다 (SERVICE.md 5.3절).

매번 컬렉션을 지우고 전체를 다시 만든다. 지운 섹션이 남지 않게 하기 위해서다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from j2a.masking import mask
from j2a.rag.allowlist import ALLOWLIST_PATH, build_allowlist, dump_allowlist, load_allowlist
from j2a.rag.chunker import Chunk, chunk_file
from j2a.rag.lock import index_lock
from j2a.rag.manifest import remove_manifest, write_manifest

COLLECTION_NAME = "guide"
GUIDE_DIR = Path("data/guide")
_COLLECTION_METADATA = {"hnsw:space": "cosine"}


def load_chunks(guide_dir: Path = GUIDE_DIR, root: Path = Path(".")) -> list[Chunk]:
    """guide_dir의 md 파일을 이름순으로 chunk로 나눈다."""
    chunks: list[Chunk] = []
    for path in sorted(guide_dir.glob("*.md")):
        chunks.extend(chunk_file(path, root))
    return chunks


def _chunk_id(chunk: Chunk) -> str:
    return f"{chunk.source}:{chunk.start_line}-{chunk.end_line}"


def open_index(embeddings: Embeddings, persist_dir: str) -> Chroma:
    """가이드 컬렉션을 연다 (검색용)."""
    return Chroma(
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=persist_dir,
        collection_metadata=_COLLECTION_METADATA,
    )


def build_index(chunks: Sequence[Chunk], embeddings: Embeddings, persist_dir: str) -> int:
    """기존 컬렉션을 지우고 chunk 전체를 다시 색인한다. 저장한 문서 수를 돌려준다."""
    open_index(embeddings, persist_dir).delete_collection()
    store = open_index(embeddings, persist_dir)
    if chunks:
        # 임베딩 API로 나가는 텍스트이므로 마스킹을 거친다.
        docs = [Document(page_content=mask(c.text), metadata=c.metadata()) for c in chunks]
        store.add_documents(docs, ids=[_chunk_id(c) for c in chunks])
    return store._collection.count()


@dataclass(frozen=True)
class IndexReport:
    files: int
    chunks: int
    actions: int
    added_uses: list[str]  # 이전 allowlist에 없던 `uses`
    removed_uses: list[str]  # 이전 allowlist에 있었는데 빠진 `uses`


def _previous_uses(allowlist_path: Path) -> set[str]:
    try:
        data = load_allowlist(allowlist_path)
        return {a["uses"] for a in data["actions"]}
    except OSError, ValueError, KeyError, TypeError, yaml.YAMLError:
        return set()


def run_index(
    embeddings: Embeddings,
    persist_dir: str,
    guide_dir: Path = GUIDE_DIR,
    allowlist_path: Path = ALLOWLIST_PATH,
    root: Path = Path("."),
) -> IndexReport:
    """`j2a index`와 UI [다시 색인] 버튼이 부르는 색인 작업 (SERVICE.md 5.3절).

    Chroma 색인, allowlist 생성, 매니페스트 기록을 한 번에 한다. 순서는 일부만 갱신되는 일을
    막도록 정했다.
    1. 매니페스트를 먼저 지운다. 이후 어디서 실패해도 다른 명령은 "색인이 없습니다"로 멈춘다.
    2. allowlist를 메모리에서 만든다. 표가 깨졌으면 임베딩 전에 AllowlistError로 실패하고
       기존 yaml은 그대로 둔다.
    3. Chroma를 다시 색인한다.
    4. allowlist yaml을 쓴다.
    5. 매니페스트를 마지막에 쓴다. 매니페스트가 있으면 색인이 끝까지 성공했다는 뜻이다.
    전체를 잠금 파일로 감싸 색인이 한 번에 하나만 돈다. 이미 돌고 있으면 IndexBusy.
    """
    with index_lock(persist_dir):
        remove_manifest(persist_dir)
        allowlist = build_allowlist(guide_dir, root)
        chunks = load_chunks(guide_dir, root)
        count = build_index(chunks, embeddings, persist_dir)

        before = _previous_uses(allowlist_path)
        uses = [a["uses"] for a in allowlist["actions"]]
        dump_allowlist(allowlist, allowlist_path)
        write_manifest(persist_dir, allowlist["guide_sha256"], allowlist_path, count)
    return IndexReport(
        files=len({c.source for c in chunks}),
        chunks=count,
        actions=len(uses),
        added_uses=[u for u in uses if u not in before],
        removed_uses=sorted(before - set(uses)),
    )

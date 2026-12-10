"""가이드 chunk를 임베딩해 Chroma에 색인한다 (SERVICE.md 5.3절).

매번 컬렉션을 지우고 전체를 다시 만든다. 지운 섹션이 남지 않게 하기 위해서다.
"""

from collections.abc import Sequence
from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from j2a.masking import mask
from j2a.rag.chunker import Chunk, chunk_file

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

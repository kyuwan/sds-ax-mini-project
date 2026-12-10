"""`search_internal_guide` tool: 사내 가이드를 Chroma에서 검색한다 (SERVICE.md 4.2절).

결과에는 `파일:줄 범위`, 섹션 제목, 줄 번호를 붙인 본문이 들어간다. LLM이 `파일:줄` 하나로
정확히 인용할 수 있게 하기 위해서다. 쿼리(임베딩 API로 나감)와 결과(LLM으로 나감)는 모두 마스킹한다.
"""

import threading
from dataclasses import dataclass

from langchain_chroma import Chroma
from langchain_core.tools import BaseTool, tool

from j2a.config import load_settings
from j2a.llm import get_embeddings
from j2a.masking import mask
from j2a.rag.index import open_index

TOP_K = 3  # SERVICE.md 5.2절. 가이드가 16개 chunk뿐이라 3개로 충분하다.
NO_RESULT = "관련 가이드 내용을 찾지 못했습니다."


class GuideIndexMissing(RuntimeError):
    """가이드 색인이 비어 있을 때 발생한다."""


@dataclass(frozen=True)
class GuideHit:
    source: str
    start_line: int
    end_line: int
    title: str
    header_path: str
    text: str


def search_guide(query: str, store: Chroma, k: int = TOP_K) -> list[GuideHit]:
    """마스킹한 쿼리로 가이드를 검색해 상위 k개를 돌려준다."""
    if store._collection.count() == 0:
        raise GuideIndexMissing("가이드 색인이 없습니다. `j2a index`를 실행하세요.")
    docs = store.similarity_search(mask(query), k=k)
    return [
        GuideHit(
            source=d.metadata["source"],
            start_line=int(d.metadata["start_line"]),
            end_line=int(d.metadata["end_line"]),
            title=d.metadata["title"],
            header_path=d.metadata["header_path"],
            text=d.page_content,
        )
        for d in docs
    ]


def format_hits(hits: list[GuideHit]) -> str:
    """검색 결과를 줄 번호가 붙은 텍스트로 만든다. 마스킹을 거친다."""
    if not hits:
        return NO_RESULT
    blocks = []
    for n, h in enumerate(hits, 1):
        numbered = "\n".join(
            f"{h.start_line + i}: {line}" for i, line in enumerate(h.text.split("\n"))
        )
        blocks.append(
            f"[{n}] {h.source}:{h.start_line}-{h.end_line} | {h.title}\n"
            f"경로: {h.header_path}\n{numbered}"
        )
    return mask("\n\n".join(blocks))


def _default_store() -> Chroma:
    settings = load_settings()
    return open_index(get_embeddings(settings), settings.chroma_persist_dir)


def make_guide_search_tool(store: Chroma | None = None) -> BaseTool:
    """`search_internal_guide` tool을 만든다. store가 없으면 처음 호출할 때 기본 색인을 연다.

    에이전트는 tool을 여러 스레드에서 동시에 부를 수 있다. Chroma `PersistentClient`를 동시에
    열면 실패하므로, 기본 색인은 락을 잡고 한 번만 연다.
    """
    state: dict[str, Chroma] = {}
    lock = threading.Lock()
    if store is not None:
        state["store"] = store

    @tool
    def search_internal_guide(query: str) -> str:
        """사내 Jenkins → GitHub Actions 전환 가이드를 검색한다.

        결과마다 `파일:시작-끝 | 섹션 제목`과 줄 번호가 붙은 본문이 나온다.
        인용할 때는 근거 줄 하나를 `파일:줄` 형식으로 쓴다.
        예: data/guide/jenkins-to-actions.md:239
        """
        with lock:
            if "store" not in state:
                state["store"] = _default_store()
        return format_hits(search_guide(query, state["store"]))

    return search_internal_guide

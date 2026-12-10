"""`list_allowed_actions` tool: 쓸 수 있는 Action 목록을 돌려준다 (SERVICE.md 4.2절, 6.3절).

RAG 검색이 아니라 `data/actions_allowlist.yaml`을 직접 읽으므로 빠지는 항목이 없다.
Converter가 `uses`를 정할 때 부른다. 프롬프트에는 목록을 넣지 않고, `uses`·용도·`source` 세 열만
짧게 돌려준다. `with` 입력이나 secret 같은 자세한 내용은 `search_internal_guide`로 찾는다.
결과는 LLM으로 나가므로 마스킹한다.
"""

from pathlib import Path

from langchain_core.tools import BaseTool, tool

from j2a.masking import mask
from j2a.rag.allowlist import ALLOWLIST_PATH, load_allowlist

PURPOSE_COLUMN = "용도"
HEADER = "uses | 용도 | source"


class AllowlistMissing(RuntimeError):
    """allowlist 파일이 없거나 읽을 수 없을 때 발생한다."""


def format_allowed_actions(allowlist_path: Path = ALLOWLIST_PATH) -> str:
    """allowlist를 `uses | 용도 | source` 짧은 목록으로 만든다. 마스킹을 거친다."""
    try:
        actions = load_allowlist(allowlist_path)["actions"]
    except (OSError, KeyError, TypeError) as exc:
        raise AllowlistMissing(
            f"{allowlist_path.as_posix()}을 읽을 수 없습니다. `j2a index`를 실행하세요."
        ) from exc
    rows = [
        f"{a['uses']} | {a.get('columns', {}).get(PURPOSE_COLUMN, '')} | {a['source']}"
        for a in actions
    ]
    return mask("\n".join([HEADER, *rows]))


def make_allowlist_tool(allowlist_path: Path = ALLOWLIST_PATH) -> BaseTool:
    """`list_allowed_actions` tool을 만든다. 호출할 때마다 파일을 읽는다."""

    @tool
    def list_allowed_actions() -> str:
        """사내에서 쓸 수 있는 GitHub Action 전체 목록을 돌려준다.

        한 줄에 `uses | 용도 | source` 하나다. 워크플로의 `uses:`에는 이 목록의 값만 글자 그대로
        쓰고, 인용 출처는 그 줄의 `source`(`파일:줄`)를 쓴다. 목록에 없는 Action은 쓰지 않는다.
        """
        return format_allowed_actions(allowlist_path)

    return list_allowed_actions

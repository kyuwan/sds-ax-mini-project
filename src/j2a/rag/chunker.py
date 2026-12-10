"""가이드 md를 H2 섹션 하나당 chunk 하나로 자른다 (SERVICE.md 5.2절).

줄 번호는 1부터 세며 `grep -n`과 같다. chunk의 `text`는 원문 `start_line~end_line` 줄을
그대로 이어 붙인 것이라, 인용 검사기가 `파일:줄`을 원문과 바로 대조할 수 있다.
"""

import re
from dataclasses import asdict, dataclass
from pathlib import Path

_H1 = re.compile(r"^# (?!#)(.+?)\s*$")
_H2 = re.compile(r"^## (?!#)(.+?)\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_PATH_SEP = " > "


@dataclass(frozen=True)
class Chunk:
    source: str  # 저장소 기준 POSIX 경로, 예: data/guide/jenkins-to-actions.md
    start_line: int  # H2 줄 (1부터)
    end_line: int  # 다음 H2 직전 줄. 끝의 빈 줄은 뺀다.
    title: str  # H2 제목
    header_path: str  # "H1 제목 > H2 제목"
    text: str  # start_line~end_line 원문 (H2 줄 포함)

    def metadata(self) -> dict[str, str | int]:
        """Chroma에 넣을 평평한 메타데이터 (본문 제외)."""
        data = asdict(self)
        del data["text"]
        return data


def chunk_markdown(text: str, source: str) -> list[Chunk]:
    """md 문자열을 H2 단위 chunk 목록으로 나눈다. 첫 H2 앞의 프리앰블은 버린다."""
    lines = text.splitlines()
    h1: str | None = None
    starts: list[tuple[int, str]] = []  # (0부터 센 줄 인덱스, H2 제목)
    in_fence = False
    for i, line in enumerate(lines):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if h1 is None and not starts and (m := _H1.match(line)):
            h1 = m.group(1)
        elif m := _H2.match(line):
            starts.append((i, m.group(1)))

    chunks: list[Chunk] = []
    for n, (start, title) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        chunks.append(
            Chunk(
                source=source,
                start_line=start + 1,
                end_line=end,
                title=title,
                header_path=f"{h1}{_PATH_SEP}{title}" if h1 else title,
                text="\n".join(lines[start:end]),
            )
        )
    return chunks


def chunk_file(path: Path, root: Path) -> list[Chunk]:
    """md 파일을 chunk로 나눈다. source는 root 기준 POSIX 경로다."""
    source = path.resolve().relative_to(root.resolve()).as_posix()
    return chunk_markdown(path.read_text(encoding="utf-8"), source)

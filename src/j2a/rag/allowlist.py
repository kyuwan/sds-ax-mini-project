"""가이드의 Action 표로 `data/actions_allowlist.yaml`을 만든다 (SERVICE.md 6.3절).

원본은 가이드 md다. 제목에 "사용 가능한 Action"이 들어간 H2 섹션마다 첫 열이 `uses`인 표를
하나씩 읽는다. 표 형식이 깨졌거나 `uses` 값에 `@ref`가 없거나 ref가 커밋 SHA 형태면 실패한다.
파일 맨 위 키 `guide_sha256`에 생성에 쓴 md의 sha256을 파일별로 기록한다.
"""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from j2a.rag.chunker import Chunk, chunk_file

ALLOWLIST_PATH = Path("data/actions_allowlist.yaml")
GUIDE_DIR = Path("data/guide")
SECTION_KEYWORD = "사용 가능한 Action"
EXPECTED_SECTIONS = 2

_HEADER = (
    "# 자동 생성 파일입니다. 직접 고치지 말고 `j2a index`를 실행하세요. 원본은 가이드 md입니다.\n"
)
_USES_HEADER = "`uses`"
_SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")
_BACKTICKED = re.compile(r"^`([^`]+)`$")
# owner/repo[/path]@ref. ref는 공백·`@` 없이 비어 있지 않아야 한다.
_USES = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@([^\s@]+)$")
_COMMIT_SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")


class AllowlistError(ValueError):
    """가이드의 Action 표에서 allowlist를 만들 수 없을 때."""


@dataclass(frozen=True)
class ActionEntry:
    uses: str
    source: str  # 그 `uses`가 있는 가이드 줄, "파일:줄"
    section: str  # H2 제목
    columns: dict[str, str] = field(default_factory=dict)  # `uses` 밖의 열 (헤더 → 값)


def _split_row(line: str) -> list[str] | None:
    """`| a | b |` 형식의 행을 칸 목록으로 나눈다. 표 행이 아니면 None."""
    stripped = line.strip()
    if not stripped.startswith("|"):
        return None
    if not stripped.endswith("|") or len(stripped) < 2:
        return []  # 표 행처럼 시작했지만 닫히지 않음 → 호출부에서 오류
    return [cell.strip() for cell in stripped[1:-1].split("|")]


def _tables(chunk: Chunk) -> Iterator[tuple[int, list[str]]]:
    """chunk 안의 연속된 표 블록을 (첫 줄 번호, 줄 목록)으로 낸다."""
    block: list[str] = []
    start = 0
    for offset, line in enumerate(chunk.text.splitlines()):
        if line.strip().startswith("|"):
            if not block:
                start = chunk.start_line + offset
            block.append(line)
        elif block:
            yield start, block
            block = []
    if block:
        yield start, block


def _check_ref(uses: str, where: str) -> None:
    m = _USES.match(uses)
    if not m:
        raise AllowlistError(f"{where}: `uses` 값 '{uses}'에 `@ref`가 없거나 형식이 틀렸습니다.")
    if _COMMIT_SHA.match(m.group(1)):
        raise AllowlistError(
            f"{where}: `uses` 값 '{uses}'의 ref가 커밋 SHA 형태입니다. 태그나 브랜치를 쓰세요."
        )


def _parse_table(chunk: Chunk, start: int, lines: list[str]) -> list[ActionEntry]:
    where = f"{chunk.source}:{start}"
    header = _split_row(lines[0])
    if not header:
        raise AllowlistError(f"{where}: 표 헤더 형식이 깨졌습니다.")
    if len(lines) < 2 or not (sep := _split_row(lines[1])) or len(sep) != len(header):
        raise AllowlistError(f"{where}: 표 헤더 다음에 구분 행(`|---|`)이 없습니다.")
    if not all(_SEPARATOR_CELL.match(cell) for cell in sep):
        raise AllowlistError(f"{where}: 표 헤더 다음에 구분 행(`|---|`)이 없습니다.")
    if len(lines) < 3:
        raise AllowlistError(f"{where}: Action 표에 행이 없습니다.")

    entries: list[ActionEntry] = []
    for offset, line in enumerate(lines[2:], start=2):
        row_where = f"{chunk.source}:{start + offset}"
        cells = _split_row(line)
        if cells is None or len(cells) != len(header):
            raise AllowlistError(
                f"{row_where}: 열 개수가 헤더와 다릅니다 "
                f"(헤더 {len(header)}개, 행 {len(cells or [])}개)."
            )
        m = _BACKTICKED.match(cells[0])
        if not m:
            raise AllowlistError(f"{row_where}: `uses` 칸은 백틱으로 감싼 값이어야 합니다.")
        uses = m.group(1).strip()
        _check_ref(uses, row_where)
        columns = dict(zip(header[1:], cells[1:], strict=True))
        entries.append(ActionEntry(uses, row_where, chunk.title, columns))
    return entries


def _section_entries(chunk: Chunk) -> list[ActionEntry]:
    tables = [
        (start, lines)
        for start, lines in _tables(chunk)
        if (header := _split_row(lines[0])) and header[0] == _USES_HEADER
    ]
    if len(tables) != 1:
        raise AllowlistError(
            f"{chunk.source}:{chunk.start_line}: '{chunk.title}' 섹션에 첫 열이 "
            f"{_USES_HEADER}인 표가 하나여야 합니다 (찾은 개수 {len(tables)})."
        )
    return _parse_table(chunk, *tables[0])


def _guide_files(guide_dir: Path) -> list[Path]:
    return sorted(guide_dir.glob("*.md"))


def _rel(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def extract_actions(guide_dir: Path = GUIDE_DIR, root: Path = Path(".")) -> list[ActionEntry]:
    """가이드 md의 Action 표에서 allowlist 항목을 뽑는다. 문제가 있으면 AllowlistError."""
    sections = [
        chunk
        for path in _guide_files(guide_dir)
        for chunk in chunk_file(path, root)
        if SECTION_KEYWORD in chunk.title
    ]
    if len(sections) != EXPECTED_SECTIONS:
        raise AllowlistError(
            f"제목에 '{SECTION_KEYWORD}'가 들어간 H2 섹션이 {EXPECTED_SECTIONS}개여야 합니다 "
            f"(찾은 개수 {len(sections)})."
        )
    entries: list[ActionEntry] = []
    seen: dict[str, str] = {}
    for chunk in sections:
        for entry in _section_entries(chunk):
            if entry.uses in seen:
                raise AllowlistError(
                    f"{entry.source}: `uses` 값 '{entry.uses}'이 중복됩니다 "
                    f"(처음 나온 곳 {seen[entry.uses]})."
                )
            seen[entry.uses] = entry.source
            entries.append(entry)
    return entries


def file_sha256(path: Path) -> str:
    """줄바꿈을 LF로 맞춘 뒤의 sha256. git autocrlf로 CRLF 체크아웃돼도 값이 같다."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def guide_hashes(guide_dir: Path = GUIDE_DIR, root: Path = Path(".")) -> dict[str, str]:
    """가이드 md 파일별 sha256 (경로 → hex)."""
    return {_rel(path, root): file_sha256(path) for path in _guide_files(guide_dir)}


def build_allowlist(guide_dir: Path = GUIDE_DIR, root: Path = Path(".")) -> dict[str, Any]:
    """allowlist 파일 내용을 만든다. `guide_sha256`이 맨 위 키다."""
    actions = extract_actions(guide_dir, root)
    return {
        "guide_sha256": guide_hashes(guide_dir, root),
        "actions": [
            {"uses": a.uses, "source": a.source, "section": a.section, "columns": a.columns}
            for a in actions
        ],
    }


def write_allowlist(
    path: Path = ALLOWLIST_PATH, guide_dir: Path = GUIDE_DIR, root: Path = Path(".")
) -> dict[str, Any]:
    """allowlist를 만들어 파일로 쓴다. 검사에 실패하면 파일을 건드리지 않는다."""
    data = build_allowlist(guide_dir, root)
    dump_allowlist(data, path)
    return data


def dump_allowlist(data: dict[str, Any], path: Path = ALLOWLIST_PATH) -> None:
    """build_allowlist가 만든 내용을 파일로 쓴다."""
    body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEADER + body, encoding="utf-8", newline="\n")


def load_allowlist(path: Path = ALLOWLIST_PATH) -> dict[str, Any]:
    """allowlist 파일을 읽는다."""
    return yaml.safe_load(path.read_text(encoding="utf-8"))

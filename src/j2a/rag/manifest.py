"""색인 매니페스트와 해시 검사 (SERVICE.md 5.3절).

`j2a index`가 끝까지 성공하면 `<CHROMA_PERSIST_DIR>/manifest.json`에 가이드 md 해시와
`actions_allowlist.yaml` 해시를 기록한다. 다른 명령은 시작할 때 `ensure_index_current()`로
지금 파일과 비교하고, 다르면 멈춘다. 재색인 없이 md만 바뀌면 인용 검사기가 새 파일의 줄을
읽게 되어 검사 결과가 틀어지기 때문이다.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from j2a.rag.allowlist import ALLOWLIST_PATH, GUIDE_DIR, file_sha256, guide_hashes

MANIFEST_NAME = "manifest.json"
INDEX_COMMAND = "`j2a index`를 실행하세요."


class IndexOutdated(Exception):
    """색인이 없거나 가이드·allowlist가 색인 때와 다를 때."""


def manifest_path(persist_dir: str | Path) -> Path:
    return Path(persist_dir) / MANIFEST_NAME


def remove_manifest(persist_dir: str | Path) -> None:
    """색인을 시작하기 전에 지운다. 도중에 실패하면 매니페스트가 없어 다른 명령이 멈춘다."""
    manifest_path(persist_dir).unlink(missing_ok=True)


def write_manifest(
    persist_dir: str | Path,
    guide_sha256: dict[str, str],
    allowlist_path: Path,
    chunks: int,
) -> dict[str, Any]:
    """색인이 끝까지 성공했을 때 마지막에 쓴다."""
    data = {
        "guide_sha256": guide_sha256,
        "allowlist_sha256": file_sha256(allowlist_path),
        "chunks": chunks,
        "indexed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    path = manifest_path(persist_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def read_manifest(persist_dir: str | Path) -> dict[str, Any] | None:
    """매니페스트를 읽는다. 없거나 깨졌으면 None."""
    try:
        data = json.loads(manifest_path(persist_dir).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) else None


def ensure_index_current(
    persist_dir: str | Path,
    guide_dir: Path = GUIDE_DIR,
    allowlist_path: Path = ALLOWLIST_PATH,
    root: Path = Path("."),
) -> None:
    """가이드 md와 allowlist가 색인 때와 같은지 확인한다. 다르면 IndexOutdated."""
    manifest = read_manifest(persist_dir)
    if manifest is None:
        raise IndexOutdated(f"가이드 색인이 없습니다. {INDEX_COMMAND}")

    recorded: dict[str, str] = manifest.get("guide_sha256") or {}
    current = guide_hashes(guide_dir, root)
    changed = sorted(
        path for path in recorded.keys() | current.keys() if recorded.get(path) != current.get(path)
    )
    if changed:
        raise IndexOutdated(
            f"가이드가 변경되었습니다. {INDEX_COMMAND} (바뀐 파일: {', '.join(changed)})"
        )

    if not allowlist_path.is_file() or file_sha256(allowlist_path) != manifest.get(
        "allowlist_sha256"
    ):
        raise IndexOutdated(
            f"{allowlist_path.as_posix()}이 색인 때와 다릅니다. 직접 고치지 말고 {INDEX_COMMAND}"
        )

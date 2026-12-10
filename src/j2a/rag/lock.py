"""색인 잠금 파일 (SERVICE.md 3.5절).

`j2a index`와 UI [다시 색인] 버튼이 같은 `run_index()`를 부르므로, 색인이 한 번에 하나만 돌도록
`<CHROMA_PERSIST_DIR>/index.lock`을 만들어 잡는다. UI는 잠금이 있는 동안 변환·질문을 막는다.
색인 도중 프로세스가 죽어 남은 잠금은 `STALE_SECONDS`가 지나면 무시한다.
"""

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOCK_NAME = "index.lock"
STALE_SECONDS = 30 * 60


class IndexBusy(Exception):
    """다른 색인이 이미 실행 중일 때."""


def lock_path(persist_dir: str | Path) -> Path:
    return Path(persist_dir) / LOCK_NAME


def _is_stale(path: Path) -> bool:
    try:
        return time.time() - path.stat().st_mtime > STALE_SECONDS
    except OSError:
        return False


def index_running(persist_dir: str | Path) -> bool:
    """색인이 실행 중인지(오래된 잠금은 빼고)."""
    path = lock_path(persist_dir)
    return path.exists() and not _is_stale(path)


@contextmanager
def index_lock(persist_dir: str | Path) -> Iterator[None]:
    """색인 잠금을 잡는다. 이미 잡혀 있으면 IndexBusy."""
    path = lock_path(persist_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    if _is_stale(path):
        path.unlink(missing_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise IndexBusy("다른 색인이 실행 중입니다. 끝난 뒤 다시 시도하세요.") from exc
    try:
        os.write(fd, f"pid={os.getpid()}\n".encode())
        os.close(fd)
        yield
    finally:
        path.unlink(missing_ok=True)

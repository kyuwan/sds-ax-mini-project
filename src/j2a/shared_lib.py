"""Shared Library 소스 읽기 (SERVICE.md 3.1절).

- CLI는 `j2a convert --lib <디렉터리>`, UI는 lib 저장소를 묶은 zip 파일 업로드로 받는다.
- `vars/`와 `src/` 아래의 `.groovy` 파일만 읽는다. 다른 파일과 디렉터리는 무시한다.
- 키는 lib 루트 기준 상대 경로(`vars/deployApp.groovy`)이고, 인용도 이 이름으로 한다
  (`vars/deployApp.groovy:12`). zip 안에 상위 폴더가 있어도(`my-lib/vars/…`) 같은 키가 된다.
- 읽을 파일이 없거나 합계가 `MAX_LIB_BYTES`를 넘으면 `SharedLibError`로 바로 실패한다.
  큰 라이브러리를 통째로 모델에 보내지 않기 위해서다.
- 마스킹은 그래프 진입 노드에서 Jenkinsfile과 함께 한다.
"""

import io
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath

LIB_DIRS = ("vars", "src")
LIB_SUFFIX = ".groovy"
MAX_LIB_BYTES = 200_000

_TOO_BIG = (
    f"Shared Library 파일 합계가 {MAX_LIB_BYTES // 1000}KB를 넘습니다. "
    "변환에 필요한 파일만 담아 다시 지정하세요."
)


class SharedLibError(ValueError):
    """Shared Library를 읽을 수 없을 때 발생한다."""


def _collect(entries: Iterable[tuple[str, int, Callable[[], bytes]]]) -> dict[str, str]:
    """(lib 루트 기준 경로, 크기, 읽기 함수)를 모아 크기 제한을 지키며 읽는다."""
    files: dict[str, str] = {}
    total = 0
    for name, size, read in entries:
        total += size
        if total > MAX_LIB_BYTES:
            raise SharedLibError(_TOO_BIG)
        try:
            files[name] = read().decode("utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError as exc:
            raise SharedLibError(f"{name}을 UTF-8로 읽을 수 없습니다.") from exc
    return files


def load_shared_lib(lib_dir: Path) -> dict[str, str]:
    """`vars/`·`src/` 아래 `.groovy` 파일을 읽어 `상대 경로 → 텍스트`로 돌려준다."""
    if not lib_dir.is_dir():
        raise SharedLibError(f"Shared Library 디렉터리가 없습니다: {lib_dir}")
    paths = [
        path
        for sub in LIB_DIRS
        if (lib_dir / sub).is_dir()
        for path in sorted((lib_dir / sub).rglob(f"*{LIB_SUFFIX}"))
        if path.is_file()
    ]
    files = _collect(
        (p.relative_to(lib_dir).as_posix(), p.stat().st_size, p.read_bytes) for p in paths
    )
    if not files:
        raise SharedLibError(
            f"{lib_dir}의 vars/·src/ 아래에 {LIB_SUFFIX} 파일이 없습니다. "
            "Shared Library 저장소 루트를 지정하세요."
        )
    return files


def _lib_relative(name: str) -> str | None:
    """zip 항목 경로에서 `vars/…`·`src/…`부터의 경로. 해당하지 않으면 None."""
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if ".." in parts or not name.endswith(LIB_SUFFIX):
        return None
    for i, part in enumerate(parts[:-1]):
        if part in LIB_DIRS:
            return "/".join(parts[i:])
    return None


def load_shared_lib_zip(data: bytes) -> dict[str, str]:
    """UI에서 올린 zip의 `vars/`·`src/` 아래 `.groovy` 파일을 읽는다. 키 규칙은 디렉터리와 같다."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SharedLibError("zip 파일을 열 수 없습니다.") from exc
    with archive:
        entries = []
        for info in sorted(archive.infolist(), key=lambda i: i.filename):
            name = None if info.is_dir() else _lib_relative(info.filename)
            if name is not None:
                entries.append((name, info.file_size, lambda i=info: archive.read(i)))
        files = _collect(entries)
    if not files:
        raise SharedLibError(
            f"zip의 vars/·src/ 아래에 {LIB_SUFFIX} 파일이 없습니다. "
            "Shared Library 저장소를 그대로 묶어 올리세요."
        )
    return files

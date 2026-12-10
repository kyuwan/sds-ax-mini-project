"""Shared Library 소스 읽기 (SERVICE.md 3.1절, `j2a convert --lib <디렉터리>`).

- `vars/`와 `src/` 아래의 `.groovy` 파일만 읽는다. 다른 파일과 디렉터리는 무시한다.
- 키는 lib 디렉터리 기준 상대 경로(`vars/deployApp.groovy`)이고, 인용도 이 이름으로 한다
  (`vars/deployApp.groovy:12`).
- 읽을 파일이 없거나 합계가 `MAX_LIB_BYTES`를 넘으면 `SharedLibError`로 바로 실패한다.
  큰 라이브러리를 통째로 모델에 보내지 않기 위해서다.
- 마스킹은 그래프 진입 노드에서 Jenkinsfile과 함께 한다.
"""

from pathlib import Path

LIB_DIRS = ("vars", "src")
LIB_SUFFIX = ".groovy"
MAX_LIB_BYTES = 200_000


class SharedLibError(ValueError):
    """Shared Library 디렉터리를 읽을 수 없을 때 발생한다."""


def load_shared_lib(lib_dir: Path) -> dict[str, str]:
    """`vars/`·`src/` 아래 `.groovy` 파일을 읽어 `상대 경로 → 텍스트`로 돌려준다."""
    if not lib_dir.is_dir():
        raise SharedLibError(f"Shared Library 디렉터리가 없습니다: {lib_dir}")
    files: dict[str, str] = {}
    total = 0
    for sub in LIB_DIRS:
        base = lib_dir / sub
        if not base.is_dir():
            continue
        for path in sorted(base.rglob(f"*{LIB_SUFFIX}")):
            if not path.is_file():
                continue
            data = path.read_bytes()
            total += len(data)
            if total > MAX_LIB_BYTES:
                raise SharedLibError(
                    f"Shared Library 파일 합계가 {MAX_LIB_BYTES // 1000}KB를 넘습니다. "
                    "변환에 필요한 파일만 담은 디렉터리를 지정하세요."
                )
            name = path.relative_to(lib_dir).as_posix()
            files[name] = data.decode("utf-8").replace("\r\n", "\n")
    if not files:
        raise SharedLibError(
            f"{lib_dir}의 vars/·src/ 아래에 {LIB_SUFFIX} 파일이 없습니다. "
            "Shared Library 저장소 루트를 지정하세요."
        )
    return files

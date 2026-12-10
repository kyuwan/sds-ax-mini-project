"""PR 생성 이름 규칙 (SERVICE.md 3.2절).

- 워크플로 이름 `<name>`: 영문 소문자·숫자·`-`만 쓴다. 대문자는 소문자로 바꾸고,
  그 밖의 문자는 `-`로 바꾼다. 연속된 `-`는 하나로 합치고 앞뒤 `-`는 지운다.
- 이름을 주지 않으면(빈 값) `ci`를 쓴다. 주었는데 정규화 결과가 비면(예: `배포`) 오류로 멈춘다.
  몰래 `ci`로 바꾸면 의도하지 않은 `ci.yml`에 커밋하거나 덮어쓸 수 있기 때문이다.
- 브랜치 `j2a/<name>-<요청ID 앞 8자>`, 파일 `.github/workflows/<name>.yml`,
  PR 제목 기본값 `ci: Jenkinsfile → GitHub Actions 전환 (<name>)`.
"""

import re

DEFAULT_NAME = "ci"
BRANCH_PREFIX = "j2a/"
WORKFLOW_DIR = ".github/workflows"
REQUEST_ID_CHARS = 8

_INVALID = re.compile(r"[^a-z0-9-]")
_DASHES = re.compile(r"-{2,}")


class InvalidName(ValueError):
    """정규화하면 남는 글자가 없는 이름이나 잘못된 요청 ID일 때 발생한다."""


def normalize_name(name: str | None) -> str:
    """워크플로 이름을 규칙대로 정규화한다. 비어 있으면 `ci`."""
    if name is None or not name.strip():
        return DEFAULT_NAME
    normalized = _DASHES.sub("-", _INVALID.sub("-", name.strip().lower())).strip("-")
    if not normalized:
        raise InvalidName(
            f"이름 '{name}'에 쓸 수 있는 글자가 없습니다. "
            "영문 소문자·숫자·`-`를 하나 이상 넣으세요."
        )
    return normalized


def branch_name(name: str, request_id: str) -> str:
    """`j2a/<name>-<요청ID 앞 8자>`."""
    short = request_id.replace("-", "")[:REQUEST_ID_CHARS].lower()
    if len(short) < REQUEST_ID_CHARS or _INVALID.search(short):
        raise InvalidName(f"요청 ID가 올바르지 않습니다: {request_id}")
    return f"{BRANCH_PREFIX}{normalize_name(name)}-{short}"


def workflow_path(name: str) -> str:
    """`.github/workflows/<name>.yml`."""
    return f"{WORKFLOW_DIR}/{normalize_name(name)}.yml"


def default_pr_title(name: str) -> str:
    """PR 제목 기본값. 승인 화면에서 고칠 수 있다."""
    return f"ci: Jenkinsfile → GitHub Actions 전환 ({normalize_name(name)})"

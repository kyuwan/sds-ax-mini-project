"""비밀값 탐지와 치환 (SERVICE.md 4.3절).

LLM, tool, 로그, 화면, PR 본문으로 나가는 모든 텍스트는 이 모듈을 거친다.
판정은 정규식 코드로만 한다. 값(리터럴)만 가리고 참조(`${{ secrets.X }}`, `$P`,
`credentials('id')` 등)와 `credentialsId` 같은 식별자는 남긴다.
"""

import re
from collections.abc import Iterable
from functools import cache

from j2a.config import load_settings

MASK = "***"

# .env 값이 이보다 짧으면 흔한 단어까지 가려질 수 있어 치환하지 않는다.
MIN_ENV_SECRET_LEN = 8
# 말로 쓴 비밀값으로 볼 최소 길이
MIN_SPOKEN_SECRET_LEN = 6

_PRIVATE_KEY = re.compile(
    r"(-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)(.*?)(-----END [A-Z0-9 ]*PRIVATE KEY-----)",
    re.DOTALL,
)
_URL_CREDENTIALS = re.compile(r"(?i)\b(https?://)[^\s/:@]+:[^\s/@]+@")
_GITHUB_TOKEN = re.compile(r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}|github_pat_\w{22,})")
_AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")

# 키 이름이 이 단어로 "끝나야" 한다. passwordVariable, credentialsId는 해당하지 않는다.
_KEY_SUFFIX = r"(?:password|passwd|pwd|token|secret|api[_-]?key|access[_-]?key|secret[_-]?key)"
_KEY_VALUE = re.compile(
    rf"(?i)(?<![\w$])(?P<key>[\w.\-]*{_KEY_SUFFIX})(?P<kq>[\"']?)(?P<sep>[ \t]*[=:][ \t]*)"
    r"(?P<value>\"[^\"\n]*\"|'[^'\n]*'|[^\s'\",;)}\]]+)"
)

# 질문에 말로 쓴 비밀값: "비밀번호는 Hunter2!@#", "my token is abc123def456"
_SPOKEN = re.compile(
    r"(?i)(?:비밀번호|패스워드|토큰|시크릿|password|token|secret)"
    r"(?P<sep>[ \t]*(?:은|는|이|가)|[ \t]*:|[ \t]+is)[ \t]*(?P<value>[!-~]+)"
)

_REFERENCE_PREFIXES = ("$", "secrets.", "env.", "params.")
_FUNCTION_CALL = re.compile(r"[A-Za-z_][\w.]*\(")


def _is_reference(value: str) -> bool:
    """값이 비밀값 자체가 아니라 다른 곳을 가리키는 참조인지 판정한다."""
    return value.startswith(_REFERENCE_PREFIXES) or bool(_FUNCTION_CALL.match(value))


def _mask_private_key(match: re.Match[str]) -> str:
    """키 본문을 가리되 줄 수는 그대로 둔다. 인용 `Jenkinsfile:줄`이 원본 줄과 맞게 하기 위해서다.

    본문의 첫 내용 줄만 `***`로 바꾸고 나머지 내용 줄은 비운다.
    """
    body = match[2].split("\n")
    first = next((i for i, part in enumerate(body) if part.strip()), None)
    masked = [MASK if i == first else "" for i in range(len(body))]
    return match[1] + "\n".join(masked) + match[3]


def _mask_key_value(match: re.Match[str]) -> str:
    value = match["value"]
    quote = value[0] if value[0] in "\"'" else ""
    inner = value[1:-1] if quote else value
    if not inner or inner == MASK or _is_reference(inner):
        return match[0]
    return f"{match['key']}{match['kq']}{match['sep']}{quote}{MASK}{quote}"


def _mask_spoken(match: re.Match[str]) -> str:
    value = match["value"].strip("\"'")
    if (
        len(value) < MIN_SPOKEN_SECRET_LEN
        or MASK in value
        or _is_reference(value)
        or not re.search(r"[^A-Za-z]", value)
    ):
        return match[0]
    return match[0][: match.start("value") - match.start()] + MASK


class Masker:
    """텍스트에서 비밀값을 찾아 `***`로 바꾼다. 여러 번 적용해도 결과가 같다."""

    def __init__(self, secret_values: Iterable[str] = ()) -> None:
        values = {v for v in secret_values if v and len(v) >= MIN_ENV_SECRET_LEN}
        # 긴 값부터 바꿔야 다른 값에 포함된 짧은 값이 먼저 바뀌지 않는다.
        self._secret_values = sorted(values, key=len, reverse=True)

    def mask(self, text: str) -> str:
        """SERVICE.md 4.3절 탐지 패턴을 순서대로 적용한 텍스트를 돌려준다."""
        text = _PRIVATE_KEY.sub(_mask_private_key, text)
        text = _URL_CREDENTIALS.sub(rf"\1{MASK}:{MASK}@", text)
        text = _GITHUB_TOKEN.sub(MASK, text)
        text = _AWS_ACCESS_KEY.sub(MASK, text)
        text = _KEY_VALUE.sub(_mask_key_value, text)
        text = _SPOKEN.sub(_mask_spoken, text)
        for value in self._secret_values:
            text = text.replace(value, MASK)
        return text


@cache
def get_masker() -> Masker:
    """`.env` 비밀값을 반영한 앱 공용 Masker. 처음 부를 때 한 번 만든다."""
    return Masker(load_settings().secret_values())


def mask(text: str) -> str:
    """앱 공용 Masker로 텍스트를 마스킹한다."""
    return get_masker().mask(text)

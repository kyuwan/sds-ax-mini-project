"""가이드 "값 변환 규칙" 표를 읽어, 계산해서 바꾼 값(단위·시간대)이 맞는지 확인한다.

인용 검사기(SERVICE.md 6.1절)가 쓴다. 어떤 Jenkins 값을 어떤 계산으로 바꾸는지는 가이드 표가
정하고, 이 모듈은 표의 "계산" 칸에 적을 수 있는 계산만 코드로 갖고 있다.

- `그대로`: 값을 바꾸지 않음
- `× N`: 정수에 N을 곱함 (예: 시간 → 분)
- `÷ N 올림`: 정수를 N으로 나눠 올림 (예: 초 → 분)
- `KST → UTC`: cron 식의 `H`를 0으로 바꾸고 시각을 UTC로 옮김 (요일이 바뀌면 하루 당김)
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

VALUE_RULE_HEADING = "값 변환 규칙"
PLACEHOLDER = "<값>"
KST_OFFSET_HOURS = 9

_CODE_SPAN = re.compile(r"`([^`]+)`")
_TABLE_CELL = re.compile(r"(?<!\\)\|")
_MULTIPLY = re.compile(r"^×\s*(\d+)$")
_DIVIDE_CEIL = re.compile(r"^÷\s*(\d+)\s*올림$")

# cron 칸: (이름, 최솟값, 최댓값)
_CRON_FIELDS = (("분", 0, 59), ("시", 0, 23), ("일", 1, 31), ("월", 1, 12), ("요일", 0, 6))


@dataclass(frozen=True)
class ValueRule:
    """가이드 표 한 줄: Jenkins 원본 꼴, Actions 필드 이름, 계산."""

    pattern: re.Pattern[str]
    field: str
    calc: str

    def applies_to(self, path: str) -> bool:
        return path == self.field or path.endswith("." + self.field)


def _jenkins_pattern(text: str) -> re.Pattern[str] | None:
    """`timeout(time: <값>, unit: 'HOURS')` → 공백·따옴표 종류를 따지지 않는 정규식."""
    if text.count(PLACEHOLDER) != 1:
        return None
    parts = []
    for ch in text.replace(PLACEHOLDER, "\x00"):
        if ch == "\x00":
            parts.append(r"\s*(.+?)\s*")
        elif ch.isspace():
            parts.append(r"\s*")
        elif ch in "'\"":
            parts.append("['\"]")
        elif ch in "(,":
            parts.append(re.escape(ch) + r"\s*")
        elif ch == ")":
            parts.append(r"\s*" + re.escape(ch))
        else:
            parts.append(re.escape(ch))
    return re.compile("".join(parts))


def value_rules(guide_lines: list[str]) -> list[ValueRule]:
    """가이드 "값 변환 규칙" 절 표의 줄. 계산 칸을 읽을 수 없는 줄은 뺀다."""
    rules = []
    inside = False
    for line in guide_lines:
        if line.startswith("## "):
            inside = VALUE_RULE_HEADING in line
            continue
        if not (inside and line.strip().startswith("|")):
            continue
        cells = [c.strip() for c in _TABLE_CELL.split(line.strip())[1:-1]]
        if len(cells) < 3:
            continue
        origin, field = _CODE_SPAN.findall(cells[0]), _CODE_SPAN.findall(cells[1])
        if not origin or not field or _calculator(cells[2]) is None:
            continue
        pattern = _jenkins_pattern(origin[0])
        if pattern:
            rules.append(ValueRule(pattern, field[0], cells[2]))
    return rules


def _calculator(calc: str) -> Callable[[str, str], bool] | None:
    """계산 칸 → (원본 값, Actions 값)을 받아 맞게 바꿨는지 돌려주는 함수."""
    calc = calc.strip()
    if calc == "그대로":
        return lambda src, dst: src.strip() == dst.strip()
    if m := _MULTIPLY.match(calc):
        k = int(m.group(1))
        return lambda src, dst: _int(src) is not None and _int(src) * k == _int(dst)
    if m := _DIVIDE_CEIL.match(calc):
        k = int(m.group(1))
        return lambda src, dst: _int(src) is not None and math.ceil(_int(src) / k) == _int(dst)
    if calc == "KST → UTC":
        return lambda src, dst: (
            (expected := kst_cron_to_utc(src)) is not None and (parse_cron(dst) == expected)
        )
    return None


def _int(text: str) -> int | None:
    try:
        return int(str(text).strip())
    except ValueError:
        return None


def converted_supported(
    path: str, value: Any, origin_lines: list[str], rules: list[ValueRule]
) -> bool:
    """값이 인용한 원본 줄의 Jenkins 값을 가이드 표의 계산대로 바꾼 것인지."""
    if isinstance(value, bool) or value is None or not origin_lines:
        return False
    text = str(value)
    for rule in rules:
        if not rule.applies_to(path):
            continue
        check = _calculator(rule.calc)
        for line in origin_lines:
            for m in rule.pattern.finditer(line):
                if check(m.group(1), text):
                    return True
    return False


# --- cron ---------------------------------------------------------------------


def _cron_field(text: str, low: int, high: int) -> frozenset[int] | None:
    """cron 칸 하나 → 값 집합. `*`, `n`, `a-b`, `,` 목록, `/n` 간격을 읽는다."""
    values: set[int] = set()
    for part in text.split(","):
        base, _, step_text = part.partition("/")
        step = _int(step_text) if step_text else 1
        if not step or step < 1:
            return None
        if base == "*":
            start, end = low, high
        elif "-" in base:
            a, _, b = base.partition("-")
            start, end = _int(a), _int(b)
        else:
            start = _int(base)
            end = high if step_text else start
        if start is None or end is None or start > end:
            return None
        values.update(range(start, end + 1, step))
    if high == 6:  # 요일의 7은 일요일(0)
        values = {0 if v == 7 else v for v in values}
    if not values or min(values) < low or max(values) > high:
        return None
    return frozenset(values)


def parse_cron(expr: str) -> tuple[frozenset[int], ...] | None:
    """5칸 cron 식 → 칸마다 값 집합. 읽을 수 없으면 None."""
    fields = str(expr).split()
    if len(fields) != len(_CRON_FIELDS):
        return None
    parsed = []
    for text, (_, low, high) in zip(fields, _CRON_FIELDS, strict=True):
        values = _cron_field(text, low, high)
        if values is None:
            return None
        parsed.append(values)
    return tuple(parsed)


def kst_cron_to_utc(expr: str) -> tuple[frozenset[int], ...] | None:
    """Jenkins cron(KST)을 Actions schedule(UTC)로 바꾼 값 집합. 한 식으로 못 바꾸면 None.

    `H`는 0으로 바꾼다(`H/15`는 0분부터 15분 간격). `H(0-29)`처럼 범위를 준 `H`는 읽지 않는다.
    9시간을 빼서 전날로 넘어가면 요일을 하루 당긴다. 날짜가 바뀌는데 일·월이 지정돼 있거나,
    전날로 넘어가는 시각과 아닌 시각이 섞였는데 요일이 지정돼 있으면 한 식으로 바꿀 수 없다.
    """
    if "H(" in expr:
        return None
    parsed = parse_cron(expr.replace("H", "0"))
    if parsed is None:
        return None
    minute, hour, day, month, weekday = parsed
    shifted = {(h - KST_OFFSET_HOURS) % 24 for h in hour}
    day_back = {h < KST_OFFSET_HOURS for h in hour}
    if day_back == {False}:
        return (minute, frozenset(shifted), day, month, weekday)
    # 날짜가 바뀌면 일·월은 `*`여야 한다(월말·월초를 한 식으로 쓸 수 없음)
    if day != frozenset(range(1, 32)) or month != frozenset(range(1, 13)):
        return None
    if weekday == frozenset(range(7)):
        return (minute, frozenset(shifted), day, month, weekday)
    if day_back == {True}:
        return (minute, frozenset(shifted), day, month, frozenset((d - 1) % 7 for d in weekday))
    return None

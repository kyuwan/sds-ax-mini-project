"""yml 줄마다 출처 붙이기 (SERVICE.md 3.5절 변환 탭).

Converter의 인용은 `jobs.build.steps[1].run` 같은 yml 경로로 위치를 가리킨다. 화면에서는 yml
줄 옆에 `파일:줄`을 보여 줘야 하므로, yml을 노드 단위로 읽어 경로마다 시작 줄을 찾는다.
값을 판정하지 않고 위치만 찾는다(판정은 citation.py가 한다).
"""

from dataclasses import dataclass, field

import yaml

from j2a.citation import _WorkflowLoader
from j2a.graph.state import Citation


@dataclass
class YamlLine:
    number: int  # 1부터
    text: str
    sources: list[str] = field(default_factory=list)


def path_lines(text: str) -> dict[str, int]:
    """yml 경로 → 그 키(배열이면 항목)가 시작하는 줄 번호(1부터). 읽을 수 없으면 빈 dict."""
    try:
        root = yaml.compose(text, Loader=_WorkflowLoader)  # noqa: S506 - SafeLoader 하위 클래스
    except yaml.YAMLError:
        return {}
    lines: dict[str, int] = {}

    def walk(node: yaml.Node, prefix: str) -> None:
        if isinstance(node, yaml.MappingNode):
            for key, value in node.value:
                path = f"{prefix}.{key.value}" if prefix else str(key.value)
                lines.setdefault(path, key.start_mark.line + 1)
                walk(value, path)
        elif isinstance(node, yaml.SequenceNode):
            for i, item in enumerate(node.value):
                path = f"{prefix}[{i}]"
                lines.setdefault(path, item.start_mark.line + 1)
                walk(item, path)

    if root is not None:
        walk(root, "")
    return lines


def annotate(text: str, citations: list[Citation]) -> tuple[list[YamlLine], list[Citation]]:
    """yml 줄 목록에 인용 출처를 붙인다. (줄 목록, 줄을 찾지 못한 인용)."""
    rows = [YamlLine(i, line) for i, line in enumerate(text.splitlines(), start=1)]
    where = path_lines(text)
    unplaced: list[Citation] = []
    for c in citations:
        number = where.get(c.yaml_path)
        if number is None or number > len(rows):
            unplaced.append(c)
            continue
        sources = rows[number - 1].sources
        if c.source not in sources:
            sources.append(c.source)
    return rows, unplaced

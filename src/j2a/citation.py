"""출처 인용 검사기 (1) 형식과 줄 확인 (SERVICE.md 6절).

Converter가 낸 `citations`를 코드로 검사한다. Chroma를 거치지 않고 파일을 직접 읽는다.
인용 하나마다 다음을 본다.

1. 형식: `source`가 `파일:줄` 하나인지 (범위·여러 개 금지)
2. 파일: `Jenkinsfile`(마스킹된 입력) 또는 가이드 폴더에 실제로 있는 md인지.
   그 밖의 경로는 읽지 않는다 (경로 조작으로 다른 파일을 읽지 못하게).
3. 줄: 1 이상, 파일 줄 수 이하인지
4. yml 경로: `yaml_path`가 yml에 있고, 그 위치의 값이 `value`와 같은지
5. 근거(느슨한 기준): 값의 조각(스칼라, 목록 원소, 여러 줄 문자열의 각 줄) 중 하나라도
   인용한 줄에 있는지

필드별 규칙(`runs-on`은 가이드만, `uses`는 allowlist 일치, 예외, 인용 누락)은 T18에서 붙인다.
"""

import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import yaml

from j2a.graph.state import ConvertResult

JENKINSFILE_SOURCE = "Jenkinsfile"  # Jenkinsfile 인용에 쓰는 파일 이름 (`Jenkinsfile:줄`)
GUIDE_DIR = Path("data/guide")

# 파일 이름은 마지막 `:` 앞까지다. Windows 절대 경로(`c:\...`)도 파일로 읽고 "없는 파일"로 처리한다.
_SOURCE = re.compile(r"^(?P<file>\S+):(?P<line>\d+)$")
_PATH = re.compile(r"^[^.\[\]]+(?:\[\d+\])*(?:\.[^.\[\]]+(?:\[\d+\])*)*$")
_PATH_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]")
_EXPR = re.compile(r"\$\{\{\s*(.+?)\s*\}\}")
_QUOTES = str.maketrans("", "", "'\"`")
_BOOL_TAG = "tag:yaml.org,2002:bool"


class _WorkflowLoader(yaml.SafeLoader):
    """GitHub Actions yml용 로더. YAML 1.1의 `on`/`off`/`yes`/`no`를 불리언으로 읽지 않는다.

    PyYAML 기본 로더는 `on:` 키를 `True`로 읽어 `on.push` 같은 경로를 찾지 못한다.
    """


_WorkflowLoader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in resolvers if tag != _BOOL_TAG]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_WorkflowLoader.add_implicit_resolver(
    _BOOL_TAG, re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def load_workflow(text: str) -> Any:
    """워크플로 yml을 읽는다. `on`은 문자열 키로 남는다."""
    return yaml.load(text, Loader=_WorkflowLoader)  # noqa: S506 - SafeLoader 하위 클래스


def _norm(text: str) -> str:
    """비교용 정규화: 따옴표·백틱을 지우고 공백을 하나로 줄인다."""
    return " ".join(text.translate(_QUOTES).split())


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def _leaves(value: Any) -> Iterator[Any]:
    if isinstance(value, Mapping):
        for v in value.values():
            yield from _leaves(v)
    elif isinstance(value, list):
        for v in value:
            yield from _leaves(v)
    else:
        yield value


def _pieces(value: Any) -> list[str]:
    """근거 비교에 쓰는 조각. `${{ secrets.X }}`는 `secrets.X`와 `X`도 조각으로 넣는다."""
    pieces: list[str] = []
    for leaf in _leaves(value):
        for line in _text(leaf).splitlines():
            if piece := _norm(line):
                pieces.append(piece)
            for expr in _EXPR.findall(line):
                pieces.extend([_norm(expr), _norm(expr.rsplit(".", 1)[-1])])
    return [p for p in pieces if p]


def resolve_path(doc: Any, path: str) -> tuple[bool, Any]:
    """`jobs.build.steps[1].run` 형식의 경로로 값을 찾는다. 배열 번호는 0부터. (찾음, 값)."""
    if not _PATH.match(path):
        return False, None
    node = doc
    for key, index in _PATH_TOKEN.findall(path):
        if index:
            if not isinstance(node, list) or int(index) >= len(node):
                return False, None
            node = node[int(index)]
        else:
            if not isinstance(node, Mapping) or key not in node:
                return False, None
            node = node[key]
    return True, node


def _same_value(node: Any, value: str) -> bool:
    if not isinstance(node, (Mapping, list)):
        return _norm(_text(node)) == _norm(value)
    try:
        return load_workflow(value) == node
    except yaml.YAMLError:
        return False


def load_sources(
    jenkinsfile: str, guide_dir: Path = GUIDE_DIR, root: Path = Path(".")
) -> dict[str, list[str]]:
    """인용할 수 있는 파일 → 줄 목록. Jenkinsfile과 가이드 폴더의 md만 들어간다."""
    sources = {JENKINSFILE_SOURCE: jenkinsfile.splitlines()}
    for path in sorted(guide_dir.glob("*.md")):
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        sources[rel] = path.read_text(encoding="utf-8").splitlines()
    return sources


def _check_one(
    yaml_path: str, value: str, source: str, doc: Any, sources: dict[str, list[str]]
) -> str | None:
    where = f"{yaml_path}: {source}"
    m = _SOURCE.match(source.strip())
    if not m:
        return f"{where} - 인용은 `파일:줄` 하나여야 합니다 (범위나 여러 줄 금지)."
    file, line_no = m.group("file"), int(m.group("line"))
    lines = sources.get(file)
    if lines is None:
        allowed = ", ".join(sources)
        return f"{where} - 인용할 수 없는 파일입니다. 인용할 수 있는 파일: {allowed}"
    if not 1 <= line_no <= len(lines):
        return f"{where} - 없는 줄입니다. {file}은 {len(lines)}줄까지 있습니다."
    found, node = resolve_path(doc, yaml_path)
    if not found:
        return f"{where} - yml에 `{yaml_path}` 경로가 없습니다 (배열 번호는 0부터)."
    if not _same_value(node, value):
        return f"{where} - 인용한 값 '{value}'이 yml의 값과 다릅니다."
    pieces = _pieces(node)
    cited = _norm(lines[line_no - 1])
    if pieces and not any(piece in cited for piece in pieces):
        return f"{where} - 인용한 줄에 값의 근거가 없습니다. 값이 나오는 줄을 인용하세요."
    return None


def check_citations(
    result: ConvertResult,
    jenkinsfile: str,
    guide_dir: Path = GUIDE_DIR,
    root: Path = Path("."),
) -> list[str]:
    """인용을 검사해 오류 목록을 돌려준다. 비어 있으면 통과.

    `jenkinsfile`은 Converter가 본 것과 같은 마스킹된 텍스트여야 줄 번호와 값이 맞는다.
    """
    try:
        doc = load_workflow(result.workflow_yaml)
    except yaml.YAMLError:
        return ["yml을 파싱할 수 없어 인용을 검사하지 못했습니다."]
    sources = load_sources(jenkinsfile, guide_dir, root)
    errors = []
    for c in result.citations:
        if error := _check_one(c.yaml_path, c.value, c.source, doc, sources):
            errors.append(error)
    return errors

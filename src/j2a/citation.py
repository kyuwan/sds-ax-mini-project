"""출처 인용 검사기 (SERVICE.md 6절).

Converter가 낸 `citations`를 코드로 검사한다. Chroma를 거치지 않고 파일을 직접 읽는다.

(1) 인용 형식과 줄 (`check_citation_lines`)
  1. 형식: `source`가 `파일:줄` 하나인지 (범위·여러 개 금지)
  2. 파일: `Jenkinsfile`(마스킹된 입력), `--lib`로 받은 SL 파일(`vars/…`, `src/…`),
     또는 가이드 폴더에 실제로 있는 md인지. SL 파일은 규칙상 Jenkinsfile과 같은 원본이다.
     그 밖의 경로는 읽지 않는다 (경로 조작으로 다른 파일을 읽지 못하게).
  3. 줄: 1 이상, 파일 줄 수 이하인지
  4. yml 경로: `yaml_path`가 yml에 있고, 그 위치의 값이 `value`와 같은지.
     LLM이 여러 줄 값을 JSON 이스케이프를 한 번 더 한 채로(줄바꿈이 역슬래시와 n 두 글자로)
     내는 일이 있어, 그대로 다르면 이스케이프를 한 번 풀어서 다시 비교한다.
  5. 근거(느슨한 기준, 경로 단위): 같은 경로의 인용 줄 중 하나라도 값의 조각(스칼라, 목록 원소,
     여러 줄 문자열의 각 줄) 하나를 담고 있으면 통과. 한 인용은 출처를, 다른 인용은 근거를
     보일 수 있다. `secrets.*` 값은 이름 규칙(아래)으로 판정하므로 근거 검사를 하지 않는다.
     `run`은 하나 더 허용한다: 명령의 단어 토큰(영문·숫자·`_`)이 모두 인용한 줄들 어딘가에
     있으면 통과. 지우기·순서 바꾸기·가이드 규칙으로 바꾸기는 되고, 새 단어를 넣으면 안 된다.
     그 밖의 경로는 자리표시자 치환도 허용한다: 인용한 가이드 줄의 `<자리표시자>`가 든 틀에
     인용한 원본 줄의 값을 넣으면 yml 값이 되는 경우. `&&`·`||` 조건은 부분마다 본다.
     계산한 값도 허용한다: 가이드 17절 표대로 Jenkins 내장 변수를 바꾼 값, 가이드 18절
     "값 변환 규칙" 표의 계산(단위, 시간대)대로 원본 값을 바꾼 값 (`value_rules.py`).

(2) 필드별 규칙 (`check_field_rules`, SERVICE.md 6.1절)
  - 예외: `${{ github.* }}`, `${{ secrets.GITHUB_TOKEN }}` 식으로만 된 값, 최상위 `name`,
    같은 yml의 job id만 가리키는 `jobs.<id>.needs` (yml 구조에서 나온 값이라 원본 근거가 없다)
  - 인용 누락: 예외가 아닌 yml 값은 모두 인용이 있어야 한다.
    스칼라 목록은 목록 경로 인용으로 충분하다.
  - `secrets.*`: 가이드 인용이 하나 이상 있고, 이름이 공용 secret이거나 Jenkinsfile
    `credentialsId`를 가이드 11절 규칙대로 바꾼 것이어야 한다.
  - `runs-on`: 가이드 인용이 하나 이상 있어야 한다. Jenkinsfile 인용은 근거로 세지 않는다.
  - `uses`: `actions_allowlist.yaml`의 값과 글자 그대로 같아야 한다.
  - `run`: 인용이 있으면 된다.
  - 그 밖: 원본(Jenkinsfile, SL) 인용이 있거나, 가이드의 "기본값" 줄을 인용해야 한다.
"""

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from j2a.graph.state import Citation, ConvertResult
from j2a.rag.allowlist import ALLOWLIST_PATH, load_allowlist
from j2a.value_rules import converted_supported, value_rules

JENKINSFILE_SOURCE = "Jenkinsfile"  # Jenkinsfile 인용에 쓰는 파일 이름 (`Jenkinsfile:줄`)
GUIDE_DIR = Path("data/guide")

# 파일 이름은 마지막 `:` 앞까지다. Windows 절대 경로(`c:\...`)도 파일로 읽고 "없는 파일"로 처리한다.
_SOURCE = re.compile(r"^(?P<file>\S+):(?P<line>\d+)$")
_PATH = re.compile(r"^[^.\[\]]+(?:\[\d+\])*(?:\.[^.\[\]]+(?:\[\d+\])*)*$")
_PATH_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]")
_EXPR = re.compile(r"\$\{\{\s*(.+?)\s*\}\}")
_SECRET_EXPR = re.compile(r"\$\{\{\s*secrets\.([A-Za-z0-9_]+)\s*\}\}")
_EXEMPT_EXPR = re.compile(r"\$\{\{\s*(?:github\.[^}]*?|secrets\.GITHUB_TOKEN)\s*\}\}")
_CREDENTIAL_ID = re.compile(r"""(?:credentialsId\s*:\s*|credentials\(\s*)['"]([^'"]+)['"]""")
_DEFAULT_BULLET = re.compile(r"^(\s*)[-*]\s+\*\*기본값\*\*")
_TABLE_SECRET = re.compile(r"`([A-Z0-9_]+)`")
_RUNNER_LABELS = re.compile(r"`\[(self-hosted(?:,\s*[\w.-]+)+)\]`")
_WORD = re.compile(r"\w+")
_PLACEHOLDER = re.compile(r"<[^<>\s]+>")
_CODE_SPAN = re.compile(r"`([^`]+)`")
_TABLE_CELL = re.compile(r"(?<!\\)\|")
_YAML_KEY = re.compile(r"^[\w-]+:\s+")
_CONDITION_SPLIT = re.compile(r"&&|\|\|")
_BLOCK_INDICATOR = re.compile(r"^[|>][-+]?[ \t]*\r?\n")
_INDEX = re.compile(r"\[(\d+)\]")
_IDENT = re.compile(r"^[A-Za-z_][\w.]*$")
_QUOTES = str.maketrans("", "", "'\"`")
_BOOL_TAG = "tag:yaml.org,2002:bool"
_NULL_TEXTS = {"", "null", "~"}

GITHUB_TOKEN = "GITHUB_TOKEN"
COMMON_SECRET_HEADING = "공용 secret"
RUNNER_HEADING = "Runner 목록"
BUILTIN_VAR_HEADING = "Jenkins 내장 변수"
DEFAULT_KEYWORD = "기본값"
SECRET_SUFFIXES = ("", "_USERNAME", "_PASSWORD", "_B64", "_USR", "_PSW")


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


# --- 값 다루기 ---------------------------------------------------------------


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


def _has_secret(value: Any) -> bool:
    return isinstance(value, str) and bool(_SECRET_EXPR.search(value))


def _is_exempt_value(value: Any) -> bool:
    """`${{ github.* }}`·`${{ secrets.GITHUB_TOKEN }}` 식과 구두점만 있는 값."""
    if not isinstance(value, str) or not _EXEMPT_EXPR.search(value):
        return False
    rest = _EXEMPT_EXPR.sub("", value)
    return not re.search(r"\w", rest)


def _pieces(value: Any) -> list[str]:
    """근거 비교에 쓰는 조각. secret이 든 값과 예외 값은 근거 검사에서 뺀다."""
    pieces: list[str] = []
    for leaf in _leaves(value):
        if _has_secret(leaf) or _is_exempt_value(leaf):
            continue
        for line in _text(leaf).splitlines():
            if piece := _norm(line):
                pieces.append(piece)
            for expr in _EXPR.findall(line):
                pieces.extend([_norm(expr), _norm(expr.rsplit(".", 1)[-1])])
    return [p for p in pieces if p]


def _run_tokens(value: Any) -> list[str]:
    """`run` 명령의 단어 토큰. secret 참조와 예외 식(`github.*` 등)은 빼고 센다."""
    text = _EXEMPT_EXPR.sub(" ", _SECRET_EXPR.sub(" ", _text(value)))
    return _WORD.findall(text)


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


def _unescaped(value: str) -> str | None:
    """JSON 문자열 이스케이프를 한 번 푼 값. 풀 것이 없거나 형식이 맞지 않으면 None."""
    if "\\" not in value:
        return None
    try:
        decoded = json.loads(f'"{value}"')
    except ValueError:
        return None
    return decoded if isinstance(decoded, str) and decoded != value else None


def _same_value(node: Any, value: str) -> bool:
    """인용의 `value`와 yml 값이 같은지 본다 (SERVICE.md 6.2절).

    그대로 비교하고, 안 맞으면 JSON 이스케이프를 한 번 푼 값과, 앞에 붙은 블록 표기
    (`|`, `>-` 등 첫 줄)를 뗀 값으로 다시 비교한다.
    """
    candidates = [value]
    if (decoded := _unescaped(value)) is not None:
        candidates.append(decoded)
    candidates += [_BLOCK_INDICATOR.sub("", v, count=1) for v in list(candidates)]
    return any(_same_value_once(node, v) for v in dict.fromkeys(candidates))


def reanchor_citations(citations: list[Citation], doc: Any) -> list[Citation]:
    """배열 번호가 밀린 인용을 같은 값이 있는 가장 가까운 번호로 옮긴다 (SERVICE.md 6.2절).

    인용의 경로에 값이 없거나 값이 다르면, 경로의 배열 번호(뒤에서부터 하나씩)를 바꿔 가며
    같은 값이 있는 가장 가까운 번호를 찾는다. 못 찾으면 그대로 둔다. 근거 줄 검사는
    옮긴 경로에서 그대로 한다.
    """
    fixed = []
    for c in citations:
        path = _reanchored_path(c.yaml_path, c.value, doc)
        fixed.append(c if path is None else c.model_copy(update={"yaml_path": path}))
    return fixed


def _reanchored_path(path: str, value: str, doc: Any) -> str | None:
    found, node = resolve_path(doc, path)
    if found and _same_value(node, value):
        return None
    for m in reversed(list(_INDEX.finditer(path))):
        found, owner = resolve_path(doc, path[: m.start()])
        if not found or not isinstance(owner, list):
            continue
        i = int(m.group(1))
        for j in sorted(range(len(owner)), key=lambda j: (abs(j - i), j)):
            if j == i:
                continue
            candidate = f"{path[: m.start()]}[{j}]{path[m.end() :]}"
            ok, node = resolve_path(doc, candidate)
            if ok and _same_value(node, value):
                return candidate
    return None


def _same_value_once(node: Any, value: str) -> bool:
    if node is None:
        return _norm(value) in _NULL_TEXTS
    if not isinstance(node, (Mapping, list)):
        return _norm(_text(node)) == _norm(value)
    try:
        return load_workflow(value) == node
    except yaml.YAMLError:
        return False


@dataclass(frozen=True)
class _Leaf:
    path: str
    value: Any
    field: str | None  # 가장 가까운 매핑 키 (목록 원소면 목록의 키)
    list_path: str | None  # 스칼라 목록의 원소면 그 목록 경로


def _is_scalar_list(value: Any) -> bool:
    return isinstance(value, list) and all(not isinstance(v, (Mapping, list)) for v in value)


def _walk(
    node: Any, path: str = "", field: str | None = None, list_path: str | None = None
) -> Iterator[_Leaf]:
    if isinstance(node, Mapping) and node:
        for key, value in node.items():
            yield from _walk(value, f"{path}.{key}" if path else str(key), str(key))
    elif isinstance(node, list) and node:
        owner = path if _is_scalar_list(node) else None
        for i, value in enumerate(node):
            yield from _walk(value, f"{path}[{i}]", field, owner)
    elif path:
        yield _Leaf(path, node, field, list_path)


_NEEDS_PATH = re.compile(r"^jobs\.[^.\[\]]+\.needs(\[\d+\])?$")


def is_job_needs(doc: Any, path: str, value: Any) -> bool:
    """`jobs.<id>.needs` 값이 모두 같은 yml의 job id인지 본다 (인용 면제, SERVICE.md 6.1절)."""
    if not _NEEDS_PATH.match(path):
        return False
    jobs = doc.get("jobs") if isinstance(doc, Mapping) else None
    if not isinstance(jobs, Mapping):
        return False
    values = value if isinstance(value, list) else [value]
    return bool(values) and all(isinstance(v, str) and v in jobs for v in values)


# --- 인용 가능한 파일 ---------------------------------------------------------


def load_sources(
    jenkinsfile: str,
    guide_dir: Path = GUIDE_DIR,
    root: Path = Path("."),
    shared_lib: Mapping[str, str] | None = None,
) -> dict[str, list[str]]:
    """인용할 수 있는 파일 → 줄 목록.

    Jenkinsfile, Shared Library 파일(`vars/…`, `src/…`), 가이드 폴더의 md만 들어간다.
    """
    sources = {JENKINSFILE_SOURCE: jenkinsfile.splitlines()}
    for name, text in (shared_lib or {}).items():
        sources[name] = text.splitlines()
    for path in sorted(guide_dir.glob("*.md")):
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        sources[rel] = path.read_text(encoding="utf-8").splitlines()
    return sources


def default_lines(lines: list[str]) -> set[int]:
    """가이드의 "기본값" 줄 번호(1부터).

    `기본값`이 있는 줄과, `- **기본값**` 항목 아래에 들여 쓴 줄(예: 15절 yaml 블록)이다.
    """
    result: set[int] = set()
    for i, line in enumerate(lines):
        if DEFAULT_KEYWORD not in line:
            continue
        result.add(i + 1)
        if m := _DEFAULT_BULLET.match(line):
            indent = len(m.group(1))
            for j in range(i + 1, len(lines)):
                nxt = lines[j]
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                    break
                result.add(j + 1)
    return result


def common_secrets(guide_lines: list[str]) -> set[str]:
    """가이드의 "공용 secret" 절 표 첫 열에 있는 secret 이름."""
    names: set[str] = set()
    inside = False
    for line in guide_lines:
        if line.startswith("#"):
            inside = COMMON_SECRET_HEADING in line
            continue
        if inside and line.strip().startswith("|"):
            first_cell = line.strip().strip("|").split("|")[0]
            names.update(_TABLE_SECRET.findall(first_cell))
    return names


def runner_labels(guide_lines: list[str]) -> set[tuple[str, ...]]:
    """가이드 "Runner 목록" 절 표에 있는 `runs-on` 라벨 배열."""
    labels: set[tuple[str, ...]] = set()
    inside = False
    for line in guide_lines:
        if line.startswith("#"):
            inside = RUNNER_HEADING in line
            continue
        if inside and line.strip().startswith("|"):
            for m in _RUNNER_LABELS.finditer(line):
                labels.add(tuple(part.strip() for part in m.group(1).split(",")))
    return labels


def builtin_vars(guide_lines: list[str]) -> list[tuple[str, list[str], str]]:
    """가이드 "Jenkins 내장 변수" 절 표: (Actions 식, Jenkins 변수 이름들, `run` 셸 변수 칸)."""
    rows = []
    inside = False
    for line in guide_lines:
        if line.startswith("#"):
            inside = BUILTIN_VAR_HEADING in line
            continue
        if not (inside and line.strip().startswith("|")):
            continue
        cells = [c.strip() for c in _TABLE_CELL.split(line.strip())[1:-1]]
        if len(cells) < 3:
            continue
        names = [n for n in _CODE_SPAN.findall(cells[0]) if _IDENT.match(n)]
        exprs = _CODE_SPAN.findall(cells[1])
        if names and exprs and exprs[0].startswith("${{"):
            rows.append((exprs[0], names, cells[2]))
    return rows


def _jenkins_var_pattern(name: str) -> re.Pattern[str]:
    """Jenkinsfile에서 변수를 쓰는 꼴: `${env.X}`, `${X}`, `$X`, `env.X`, `X`."""
    n = re.escape(name)
    return re.compile(
        rf"\$\{{\s*(?:env\.)?{n}\s*\}}|\$(?:env\.)?{n}(?![\w.])|(?<![\w.$])(?:env\.)?{n}(?![\w])"
    )


def _substituted_supported(
    value: Any, origin_lines: list[str], var_rows: list[tuple[str, list[str], str]]
) -> bool:
    """17절 표대로 Jenkins 변수를 Actions 식으로 바꾼 값인지 (SERVICE.md 6.1절).

    값의 Actions 식과 원본 줄의 Jenkins 변수를 같은 표시로 바꾼 뒤, 값의 줄 하나가 원본 줄에
    그대로 있으면 근거로 인정한다.
    """
    if not isinstance(value, str) or "${{" not in value or not origin_lines:
        return False
    text = value
    rows = sorted(var_rows, key=lambda r: -len(r[0]))
    for i, (expr, _, _) in enumerate(rows):
        text = re.sub(r"\s*".join(map(re.escape, expr.split())), f"\x00V{i}\x00", text)
    if "\x00" not in text:
        return False
    lines = []
    for line in origin_lines:
        for i, (_, names, _) in enumerate(rows):
            for name in sorted(names, key=len, reverse=True):
                line = _jenkins_var_pattern(name).sub(f"\x00V{i}\x00", line)
        lines.append(_norm(line))
    pieces = [_norm(x) for x in text.splitlines() if _norm(x)]
    return any(p in line for p in pieces for line in lines)


def _shell_words_for(
    origin_lines: list[str], var_rows: list[tuple[str, list[str], str]]
) -> set[str]:
    """원본 줄에 나온 Jenkins 변수에 대응하는 17절 셸 변수 단어 (`run` 근거용)."""
    words: set[str] = set()
    for _, names, shell in var_rows:
        if any(_jenkins_var_pattern(n).search(line) for n in names for line in origin_lines):
            words.update(_WORD.findall(" ".join(_CODE_SPAN.findall(shell))))
    return words


def _runs_on_errors(doc: Mapping, labels: set[tuple[str, ...]]) -> list[str]:
    """job마다 `runs-on`이 가이드 Runner 목록의 라벨 배열과 같은지 본다.

    `${{ }}` 식으로 정한 값은 코드로 확인할 수 없으므로 건너뛴다.
    """
    jobs = doc.get("jobs")
    if not isinstance(jobs, Mapping):
        return []
    errors = []
    for name, job in jobs.items():
        if not isinstance(job, Mapping) or "runs-on" not in job:
            continue
        value = job["runs-on"]
        items = value if isinstance(value, list) else [value]
        texts = tuple(_text(v) for v in items)
        if any("${{" in v for v in texts) or texts in labels:
            continue
        errors.append(
            f"jobs.{name}.runs-on: 라벨 {list(texts)}은 가이드 2절 사내 Runner 목록에 없습니다. "
            "GitHub 호스팅 runner(`ubuntu-latest` 등)는 쓸 수 없고, "
            "표의 라벨 배열을 그대로 써야 합니다."
        )
    return errors


def derived_secrets(jenkinsfile: str) -> set[str]:
    """원본(Jenkinsfile, SL) `credentialsId`를 가이드 11절 이름 규칙대로 바꾼 secret 이름.

    접미사(`_USERNAME` 등)를 붙인 이름도 포함한다.
    """
    names: set[str] = set()
    for cred_id in _CREDENTIAL_ID.findall(jenkinsfile):
        base = re.sub(r"[-.]", "_", cred_id).upper()
        names.update(base + suffix for suffix in SECRET_SUFFIXES)
    return names


# --- (1) 인용 형식과 줄 -------------------------------------------------------


@dataclass(frozen=True)
class _Cited:
    yaml_path: str
    source: str
    file: str
    line: int


def _check_one(
    yaml_path: str, value: str, source: str, doc: Any, sources: dict[str, list[str]]
) -> tuple[str | None, _Cited | None]:
    where = f"{yaml_path}: {source}"
    m = _SOURCE.match(source.strip())
    if not m:
        return f"{where} - 인용은 `파일:줄` 하나여야 합니다 (범위나 여러 줄 금지).", None
    file, line_no = m.group("file"), int(m.group("line"))
    lines = sources.get(file)
    if lines is None:
        allowed = ", ".join(sources)
        return f"{where} - 인용할 수 없는 파일입니다. 인용할 수 있는 파일: {allowed}", None
    if not 1 <= line_no <= len(lines):
        return f"{where} - 없는 줄입니다. {file}은 {len(lines)}줄까지 있습니다.", None
    found, node = resolve_path(doc, yaml_path)
    if not found:
        return f"{where} - yml에 `{yaml_path}` 경로가 없습니다 (배열 번호는 0부터).", None
    if not _same_value(node, value):
        return f"{where} - 인용한 값 '{value}'이 yml의 값과 다릅니다.", None
    return None, _Cited(yaml_path, source.strip(), file, line_no)


def _is_run_path(path: str) -> bool:
    return path == "run" or path.endswith(".run")


def _guide_templates(line: str) -> list[re.Pattern[str]]:
    """가이드 줄의 코드 조각 중 `<자리표시자>`가 든 것을 비교용 정규식으로 바꾼다.

    표 줄이면 첫 칸(Jenkins 쪽)은 빼고 본다. `if: ` 같은 앞 키는 떼고, 같은 자리표시자가
    두 번 나오면 같은 값이어야 한다. 비교는 `_norm`을 거친 텍스트끼리 한다.
    """
    text = line.strip()
    if text.startswith("|"):
        text = "|".join(_TABLE_CELL.split(text)[2:])
    patterns = []
    for span in _CODE_SPAN.findall(text):
        body = _norm(_YAML_KEY.sub("", span.strip()))
        names = _PLACEHOLDER.findall(body)
        # 자리표시자만 있는 조각(설명 칸의 `<브랜치>` 등)은 아무 값에나 맞으므로 틀로 쓰지 않는다
        if not names or not _WORD.search(_PLACEHOLDER.sub("", body)):
            continue
        literals = _PLACEHOLDER.split(body)
        regex, seen = re.escape(literals[0]), {}
        for name, literal in zip(names, literals[1:], strict=True):
            if name in seen:
                regex += f"(?P={seen[name]})"
            else:
                seen[name] = f"p{len(seen)}"
                regex += f"(?P<{seen[name]}>.+?)"
            regex += re.escape(literal)
        patterns.append(re.compile(regex))
    return patterns


def _in_line(value: str, line: str) -> bool:
    """원본 줄에 값이 단어 단위로 있는지 (`master`가 `mastery`에 걸리지 않게)."""
    return re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", line) is not None


def _template_supported(
    value: Any, group: list[_Cited], sources: dict[str, list[str]], origin_files: frozenset[str]
) -> bool:
    """가이드 규칙의 `<자리표시자>`에 원본 값을 넣어 만든 값인지 (SERVICE.md 6.1절).

    `&&`·`||`로 이은 조건은 부분마다 본다. 각 부분은 인용한 줄에 그대로 있거나, 인용한
    가이드 줄의 틀과 맞고 자리표시자 값이 모두 인용한 원본(Jenkinsfile, SL) 줄에 있어야 한다.
    """
    if not isinstance(value, str):
        return False
    text = value.strip()
    if m := _EXPR.fullmatch(text):
        text = m.group(1)
    guide = [sources[c.file][c.line - 1] for c in group if c.file not in origin_files]
    origin = [_norm(sources[c.file][c.line - 1]) for c in group if c.file in origin_files]
    templates = [p for line in guide for p in _guide_templates(line)]
    if not templates or not origin:
        return False
    lines = [_norm(sources[c.file][c.line - 1]) for c in group]
    for part in _CONDITION_SPLIT.split(_norm(text)):
        part = part.strip()
        while part.startswith("(") and part.endswith(")"):
            part = part[1:-1].strip()
        if not part or any(part in line for line in lines):
            continue
        if not any(
            (m := p.fullmatch(part))
            and all(any(_in_line(v, o) for o in origin) for v in m.groupdict().values())
            for p in templates
        ):
            return False
    return True


def _collect(
    result: ConvertResult,
    doc: Any,
    sources: dict[str, list[str]],
    origin_files: frozenset[str] = frozenset({JENKINSFILE_SOURCE}),
) -> tuple[list[str], list[_Cited]]:
    errors: list[str] = []
    cited: list[_Cited] = []
    guide_lines = [line for f, ls in sources.items() if f not in origin_files for line in ls]
    var_rows = builtin_vars(guide_lines)
    rules = value_rules(guide_lines)
    for c in reanchor_citations(result.citations, doc):
        error, ok = _check_one(c.yaml_path, c.value, c.source, doc, sources)
        if error:
            errors.append(error)
        if ok:
            cited.append(ok)
    # 근거는 경로 단위로 본다: 같은 경로의 인용 줄 중 하나라도 값의 조각을 담고 있으면 통과
    by_path: dict[str, list[_Cited]] = {}
    for c in cited:
        by_path.setdefault(c.yaml_path, []).append(c)
    for path, group in by_path.items():
        value = resolve_path(doc, path)[1]
        if path == "name" or is_job_needs(doc, path, value):
            continue
        pieces = _pieces(value)
        lines = [_norm(sources[c.file][c.line - 1]) for c in group]
        if not pieces or any(p in line for p in pieces for line in lines):
            continue
        srcs = ", ".join(c.source for c in group)
        origin_lines = [sources[c.file][c.line - 1] for c in group if c.file in origin_files]
        if _is_run_path(path):
            cited_words = {w for c in group for w in _WORD.findall(sources[c.file][c.line - 1])}
            cited_words |= _shell_words_for(origin_lines, var_rows)
            missing = [w for w in dict.fromkeys(_run_tokens(value)) if w not in cited_words]
            if not missing:
                continue
            shown = ", ".join(missing[:5]) + (" 등" if len(missing) > 5 else "")
            errors.append(
                f"{path}: {srcs} - 인용한 줄에 값의 근거가 없습니다. "
                f"명령의 단어 '{shown}'이 인용한 줄 어디에도 없습니다. "
                "원본 명령 줄과, 명령을 바꿨다면 그 근거인 가이드 규칙 줄을 함께 인용하세요."
            )
            continue
        if _template_supported(value, group, sources, origin_files):
            continue
        if converted_supported(path, value, origin_lines, rules) or _substituted_supported(
            value, origin_lines, var_rows
        ):
            continue
        message = (
            f"{path}: {srcs} - 인용한 줄에 값의 근거가 없습니다. 값이 나오는 줄을 인용하세요. "
            "가이드 규칙의 `<자리표시자>`에 원본 값을 넣었다면 그 가이드 줄과 값이 있는 원본 줄을 "
            "함께 인용하세요."
        )
        if all(c.file in origin_files for c in group):
            message += _guide_hint(path, pieces, sources, origin_files)
        errors.append(message)
    return errors, cited


_HINT_LIMIT = 3


def _guide_hint(
    path: str, pieces: list[str], sources: dict[str, list[str]], origin_files: frozenset[str]
) -> str:
    """원본 줄만 인용해 실패했을 때, 값이 글자 그대로 있는 가이드 줄을 알려 주는 문구.

    `shell: cmd`처럼 "필드: 값"이 있는 줄을 먼저 찾고, 없으면 값만 있는 줄을 찾는다.
    `cmd` 같은 짧은 값은 다른 규칙 줄(`sh 'cmd'`)에도 들어 있기 때문이다.
    재시도에서 모델이 같은 원본 줄만 다시 인용하는 일을 줄이려는 안내일 뿐, 판정은 바꾸지 않는다.
    """
    field = _INDEX.sub("", path.rsplit(".", 1)[-1])
    found = _guide_lines_with(
        [f"{field}: {p}" for p in pieces], sources, origin_files
    ) or _guide_lines_with(pieces, sources, origin_files)
    if not found:
        return ""
    shown = ", ".join(found)
    return (
        " 원본 줄만 인용했습니다. 원본을 가이드 규칙으로 바꾼 값이면"
        " 지금 인용한 원본 줄은 그대로 두고, 그 규칙 줄을 함께 인용하세요."
        f" 값이 글자 그대로 있는 가이드 줄: {shown}."
        f" 예: citations의 원본 줄 항목은 지우지 말고, 같은 yaml_path `{path}`에"
        f" source `{found[0]}` 항목을 하나 더 넣으세요."
    )


def _guide_lines_with(
    needles: list[str], sources: dict[str, list[str]], origin_files: frozenset[str]
) -> list[str]:
    """`needles` 중 하나가 든 가이드 줄의 `파일:줄`을 앞에서부터 최대 `_HINT_LIMIT`개."""
    found: list[str] = []
    for file, lines in sources.items():
        if file in origin_files:
            continue
        for no, line in enumerate(lines, 1):
            normed = _norm(line)
            if any(n in normed for n in needles):
                found.append(f"{file}:{no}")
                if len(found) >= _HINT_LIMIT:
                    return found
    return found


# --- (2) 필드별 규칙 ----------------------------------------------------------


def _field_errors(
    leaf: _Leaf,
    cites: list[_Cited],
    sources: dict[str, list[str]],
    defaults: dict[str, set[int]],
    allowed_uses: set[str],
    allowed_secrets: set[str],
    origin_files: frozenset[str],
) -> list[str]:
    path = leaf.path
    guide = [c for c in cites if c.file not in origin_files]
    from_origin = any(c.file in origin_files for c in cites)

    if _has_secret(leaf.value):
        errors = []
        if not guide:
            errors.append(
                f"{path}: secret 참조는 사내 가이드 줄(11절 이름 규칙)을 인용해야 합니다."
            )
        for name in _SECRET_EXPR.findall(leaf.value):
            if name != GITHUB_TOKEN and name not in allowed_secrets:
                errors.append(
                    f"{path}: secret 이름 '{name}'은 가이드 공용 secret도 아니고 Jenkinsfile "
                    "credentialsId를 11절 규칙(대문자, `-`·`.` → `_`)대로 바꾼 이름도 아닙니다."
                )
        return errors
    if leaf.field == "runs-on":
        if not guide:
            return [
                f"{path}: `runs-on`은 사내 가이드 줄을 인용해야 합니다 "
                "(Jenkinsfile 줄은 근거로 세지 않습니다)."
            ]
        return []
    if leaf.field == "uses":
        if leaf.value not in allowed_uses:
            return [
                f"{path}: `uses` 값 '{leaf.value}'은 Action allowlist에 없습니다. "
                "`list_allowed_actions` 목록의 값만 글자 그대로 쓰세요."
            ]
        return []
    if leaf.field == "run" or from_origin:
        return []
    if not any(c.line in defaults.get(c.file, set()) for c in guide):
        return [
            f'{path}: Jenkinsfile에 없는 값은 가이드에 "기본값"으로 적힌 것만 쓸 수 있습니다. '
            "값이 나온 Jenkinsfile 줄이나 가이드의 기본값 줄을 인용하세요. "
            "가이드 줄만 인용했습니다. Jenkinsfile(또는 Shared Library)의 요소를 가이드 규칙으로 "
            "바꾼 값이면(예: `always {` → `if: always()`) "
            "지금 인용한 가이드 규칙 줄은 그대로 두고, 그 요소가 있는 원본 줄을 함께 인용하세요. "
            f"예: citations의 가이드 줄 항목은 지우지 말고, 같은 yaml_path `{path}`에 "
            "source `Jenkinsfile:<그 요소가 있는 줄>` 항목을 하나 더 넣으세요."
        ]
    return []


def check_field_rules(
    doc: Any,
    cited: list[_Cited],
    sources: dict[str, list[str]],
    allowed_uses: set[str],
    allowed_secrets: set[str],
    origin_files: frozenset[str] = frozenset({JENKINSFILE_SOURCE}),
) -> list[str]:
    """yml 값마다 인용 누락과 필드별 허용 출처를 검사한다 (SERVICE.md 6.1절).

    `origin_files`는 원본 파일(Jenkinsfile, SL 파일)이다. 그 밖의 파일은 가이드로 본다.
    """
    by_path: dict[str, list[_Cited]] = {}
    for c in cited:
        by_path.setdefault(c.yaml_path, []).append(c)
    defaults = {f: default_lines(ls) for f, ls in sources.items() if f not in origin_files}

    errors: list[str] = []
    for leaf in _walk(doc):
        if leaf.path == "name" or _is_exempt_value(leaf.value):
            continue
        if is_job_needs(doc, leaf.path, leaf.value):
            continue
        cites = by_path.get(leaf.path, []) + by_path.get(leaf.list_path or "", [])
        if not cites:
            errors.append(f"{leaf.path}: 인용이 없습니다. 이 값의 근거 `파일:줄`을 인용하세요.")
            continue
        errors.extend(
            _field_errors(
                leaf, cites, sources, defaults, allowed_uses, allowed_secrets, origin_files
            )
        )
    return errors


# --- 진입점 -------------------------------------------------------------------


def check_citations(
    result: ConvertResult,
    jenkinsfile: str,
    guide_dir: Path = GUIDE_DIR,
    root: Path = Path("."),
    allowlist_path: Path = ALLOWLIST_PATH,
    shared_lib: Mapping[str, str] | None = None,
) -> list[str]:
    """인용 형식·줄·근거와 필드별 규칙을 검사해 오류 목록을 돌려준다. 비어 있으면 통과.

    `jenkinsfile`과 `shared_lib`(SL 파일 경로 → 텍스트)은 Converter가 본 것과 같은 마스킹된
    텍스트여야 줄 번호와 값이 맞는다. SL 파일은 규칙상 Jenkinsfile과 같은 원본으로 본다.
    """
    try:
        doc = load_workflow(result.workflow_yaml)
    except yaml.YAMLError:
        return ["yml을 파싱할 수 없어 인용을 검사하지 못했습니다."]
    lib = dict(shared_lib or {})
    sources = load_sources(jenkinsfile, guide_dir, root, lib)
    origin, allowed_uses, allowed_secrets = _rule_inputs(jenkinsfile, lib, sources, allowlist_path)
    errors, cited = _collect(result, doc, sources, origin)
    errors += check_field_rules(doc, cited, sources, allowed_uses, allowed_secrets, origin)
    return errors


def _rule_inputs(
    jenkinsfile: str,
    lib: Mapping[str, str],
    sources: dict[str, list[str]],
    allowlist_path: Path,
) -> tuple[frozenset[str], set[str], set[str]]:
    """원본 파일 목록, 허용 `uses`, 허용 secret 이름."""
    origin = frozenset({JENKINSFILE_SOURCE, *lib})
    allowed_uses = {a["uses"] for a in load_allowlist(allowlist_path)["actions"]}
    guide_lines = [line for f, ls in sources.items() if f not in origin for line in ls]
    origin_text = "\n".join([jenkinsfile, *lib.values()])
    allowed_secrets = common_secrets(guide_lines) | derived_secrets(origin_text)
    return origin, allowed_uses, allowed_secrets


def check_edited_workflow(
    result: ConvertResult,
    jenkinsfile: str,
    guide_dir: Path = GUIDE_DIR,
    root: Path = Path("."),
    allowlist_path: Path = ALLOWLIST_PATH,
    shared_lib: Mapping[str, str] | None = None,
) -> tuple[list[str], list[Citation], list[str]]:
    """사람이 승인 화면에서 고친 yml의 수정 검증 (SERVICE.md 3.2·6.1절).

    `result.workflow_yaml`은 고친 yml, `result.citations`는 그 전의 인용이다.
    - `uses`는 allowlist와 글자 그대로 같아야 하고, `secrets.*` 이름은 규칙을 따라야 한다.
    - job의 `runs-on`은 가이드 2절 Runner 목록의 라벨 배열과 같아야 한다.
    - 출처 근거 검사는 하지 않는다. 경로와 값이 그대로인 인용만 남기고, 인용이 없는 값의
      경로는 "사람이 수정한 값"으로 돌려준다. actionlint는 호출하는 쪽이 따로 돌린다.
    돌려주는 값: (오류, 남은 인용, 사람이 수정한 경로)
    """
    try:
        doc = load_workflow(result.workflow_yaml)
    except yaml.YAMLError:
        return ["yml을 파싱할 수 없습니다."], [], []
    if not isinstance(doc, Mapping):
        return ["yml 최상위가 매핑이 아닙니다."], [], []
    lib = dict(shared_lib or {})
    sources = load_sources(jenkinsfile, guide_dir, root, lib)
    origin, allowed_uses, allowed_secrets = _rule_inputs(jenkinsfile, lib, sources, allowlist_path)
    guide_lines = [line for f, ls in sources.items() if f not in origin for line in ls]

    kept = []
    for c in result.citations:
        found, node = resolve_path(doc, c.yaml_path)
        if found and _same_value(node, c.value):
            kept.append(c)
    covered = {c.yaml_path for c in kept}

    errors: list[str] = _runs_on_errors(doc, runner_labels(guide_lines))
    edited: list[str] = []
    for leaf in _walk(doc):
        if leaf.field == "uses" and leaf.value not in allowed_uses:
            errors.append(
                f"{leaf.path}: `uses` 값 '{leaf.value}'은 Action allowlist에 없습니다. "
                "allowlist에 있는 값만 글자 그대로 쓰세요."
            )
        if _has_secret(leaf.value):
            for name in _SECRET_EXPR.findall(leaf.value):
                if name != GITHUB_TOKEN and name not in allowed_secrets:
                    errors.append(
                        f"{leaf.path}: secret 이름 '{name}'은 가이드 공용 secret도 아니고 "
                        "Jenkinsfile credentialsId를 11절 규칙대로 바꾼 이름도 아닙니다."
                    )
        if leaf.path == "name" or _is_exempt_value(leaf.value):
            continue
        if leaf.path not in covered and (leaf.list_path or "") not in covered:
            edited.append(leaf.path)
    return errors, kept, edited


def check_citation_lines(
    result: ConvertResult,
    jenkinsfile: str,
    guide_dir: Path = GUIDE_DIR,
    root: Path = Path("."),
) -> list[str]:
    """(1) 인용 형식·줄·근거만 검사한다 (필드별 규칙 제외)."""
    try:
        doc = load_workflow(result.workflow_yaml)
    except yaml.YAMLError:
        return ["yml을 파싱할 수 없어 인용을 검사하지 못했습니다."]
    return _collect(result, doc, load_sources(jenkinsfile, guide_dir, root))[0]

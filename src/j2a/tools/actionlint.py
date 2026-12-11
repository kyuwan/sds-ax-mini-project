"""`validate_workflow`: actionlint로 워크플로 yml을 검증한다 (SERVICE.md 4.2절).

LLM tool로 등록하지 않고 Validator 노드가 직접 호출한다.
- yml은 임시 파일 없이 stdin으로 넘기고, 결과는 JSON 형식으로 받는다.
- 사내 self-hosted runner 라벨은 가이드 2절 표에서 코드로 뽑아 actionlint 설정으로 넘긴다.
  가이드 md가 유일한 원본이므로 라벨을 따로 적어 두지 않는다.
- 오류 문자열은 Converter(LLM)로 넘어가므로 마스킹한다.
- 가이드 allowlist에 있는 `uses`의 "action is too old" 오류는 뺀다. 가이드가 정한 버전(예:
  `actions/upload-artifact@v3`)을 actionlint가 낡았다고 막으면 어떤 변환도 통과할 수 없기
  때문이다. allowlist 밖의 `uses`와 다른 종류의 오류는 그대로 둔다.
"""

import json
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

from j2a.config import load_settings
from j2a.masking import mask
from j2a.rag.allowlist import ALLOWLIST_PATH, load_allowlist
from j2a.rag.index import GUIDE_DIR

GUIDE_FILE = GUIDE_DIR / "jenkins-to-actions.md"
RUNNER_SECTION = "## 2. 사내 Runner 목록"
STDIN_FILENAME = "workflow.yml"
TIMEOUT_SECONDS = 60

_LABELS_CELL = re.compile(r"`\[([^\]]+)\]`")
_TOO_OLD = re.compile(r'^the runner of "([^"]+)" action is too old to run on GitHub Actions')


class ActionlintMissing(RuntimeError):
    """actionlint 경로가 설정에 없거나 실행 파일이 없을 때 발생한다."""


class ActionlintFailed(RuntimeError):
    """actionlint가 검증 결과가 아닌 실행 오류로 끝났을 때 발생한다."""


def guide_runner_labels(guide_text: str) -> list[str]:
    """가이드 2절 runner 표의 `runs-on` 라벨을 모두 뽑는다(`self-hosted` 제외, 순서 유지).

    표를 찾지 못하거나 라벨이 하나도 없으면 ValueError.
    """
    lines = guide_text.splitlines()
    try:
        start = lines.index(RUNNER_SECTION) + 1
    except ValueError:
        raise ValueError(f"가이드에서 `{RUNNER_SECTION}` 섹션을 찾지 못했습니다.") from None
    labels: list[str] = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        m = _LABELS_CELL.fullmatch(cells[1])
        if not m:
            continue
        for label in (x.strip() for x in m.group(1).split(",")):
            if label and label != "self-hosted" and label not in labels:
                labels.append(label)
    if not labels:
        raise ValueError(f"가이드 `{RUNNER_SECTION}` 표에서 runner 라벨을 찾지 못했습니다.")
    return labels


def is_allowed_too_old(err: dict, allowed_uses: set[str]) -> bool:
    """allowlist에 있는 `uses`에 대한 "action is too old" 오류인지 본다."""
    if err.get("kind") != "action":
        return False
    m = _TOO_OLD.match(err.get("message") or "")
    return bool(m) and m.group(1) in allowed_uses


def _allowed_uses(allowlist_path: Path) -> set[str]:
    return {a["uses"] for a in load_allowlist(allowlist_path)["actions"]}


def _format_error(err: dict) -> str:
    return f"{err.get('line')}:{err.get('column')}: {err.get('message')} [{err.get('kind')}]"


def _resolve_path(actionlint_path: str | None) -> str:
    if actionlint_path is None:
        settings = load_settings()
        try:
            settings.require("actionlint")
        except Exception as exc:
            raise ActionlintMissing(str(exc)) from exc
        actionlint_path = settings.actionlint_path
    if not actionlint_path or not Path(actionlint_path).is_file():
        raise ActionlintMissing(f"actionlint 실행 파일이 없습니다: {actionlint_path}")
    # Windows CreateProcess는 `bin/actionlint.exe` 같은 상대 경로를 못 찾으므로 절대 경로로 넘긴다.
    return str(Path(actionlint_path).resolve())


def validate_workflow(
    yaml_text: str,
    actionlint_path: str | None = None,
    guide_file: Path = GUIDE_FILE,
    allowlist_path: Path = ALLOWLIST_PATH,
) -> list[str]:
    """yml을 검증해 오류 목록(`줄:열: 메시지 [종류]`)을 돌려준다. 통과하면 빈 목록."""
    exe = _resolve_path(actionlint_path)
    labels = guide_runner_labels(Path(guide_file).read_text(encoding="utf-8"))
    config = {"self-hosted-runner": {"labels": labels}}

    with tempfile.TemporaryDirectory() as tmp:
        config_path = Path(tmp) / "actionlint.yaml"
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        proc = subprocess.run(
            [
                exe,
                "-config-file",
                str(config_path),
                "-format",
                "{{json .}}",
                "-stdin-filename",
                STDIN_FILENAME,
                "-",
            ],
            input=yaml_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
        )

    if proc.returncode == 0:
        return []
    if proc.returncode == 1:
        allowed = _allowed_uses(allowlist_path)
        errors = [e for e in json.loads(proc.stdout or "[]") if not is_allowed_too_old(e, allowed)]
        return [mask(_format_error(e)) for e in errors]
    raise ActionlintFailed(
        mask(f"actionlint 실행 실패(종료 코드 {proc.returncode}): {proc.stderr.strip()}")
    )

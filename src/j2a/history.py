"""변환 기록 (SERVICE.md 3.5절 변환 기록 탭).

`j2a convert`·`j2a pr`과 UI가 변환(또는 PR 요청)을 마칠 때마다 결과를 `history/`에
요청 하나당 JSON 파일 하나로 남긴다. 저장 전에 모든 텍스트를 마스킹한다.
최근 `MAX_RECORDS`개만 두고 오래된 것은 지운다.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from j2a.graph.nodes.report import build_report
from j2a.graph.state import J2AState
from j2a.logging_setup import bind_request_id, log_event
from j2a.masking import mask

HISTORY_DIR = Path("history")
MAX_RECORDS = 100
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def _masked(value: Any) -> Any:
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list):
        return [_masked(v) for v in value]
    if isinstance(value, dict):
        return {k: _masked(v) for k, v in value.items()}
    return value


def build_record(state: J2AState, source_name: str, via: str) -> dict[str, Any]:
    """변환 상태로 기록 한 건을 만든다. 텍스트는 모두 마스킹한다."""
    result = state.get("result")
    passed = not state.get("validation_errors") and result is not None
    attempts = state.get("attempts", 0)
    record = {
        "request_id": state["request_id"],
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_name": source_name,
        "via": via,  # cli | ui
        "passed": passed,
        "attempts": attempts + 1 if passed else attempts,  # 통과한 시도까지 센다
        "has_shared_lib": bool(state.get("shared_lib")),
        "jenkinsfile": state.get("jenkinsfile") or "",
        "yaml": result.workflow_yaml if result is not None else None,
        "citations": [c.model_dump() for c in result.citations] if result is not None else [],
        "report": build_report(state),
    }
    if state.get("intent") == "pr":
        # PR 경로: 승인·거부·실패 결과를 함께 남긴다. 거부한 yml과 보고서도 여기 남는다(3.2절).
        review = state.get("review") or {}
        target = state.get("pr_target") or {}
        record["pr"] = {
            "repo": state.get("repo"),
            "status": state.get("pr_status"),
            "url": state.get("pr_url"),
            "branch": target.get("branch"),
            "path": target.get("path"),
            "decision": review.get("decision"),
            "reviewer": review.get("reviewer"),
            "decided_at": review.get("decided_at"),
            "edited_paths": list(state.get("edited_paths") or []),
        }
    return _masked(record)


def _prune(history_dir: Path, keep: int) -> None:
    files = sorted(history_dir.glob("*.json"))
    for path in files[: max(0, len(files) - keep)]:
        path.unlink(missing_ok=True)


def save_record(
    record: dict[str, Any], history_dir: Path | None = None, keep: int | None = None
) -> Path:
    """기록을 저장하고 오래된 기록을 지운다. 파일 이름은 시각순으로 정렬된다."""
    history_dir = Path(history_dir if history_dir is not None else HISTORY_DIR)
    keep = keep if keep is not None else MAX_RECORDS
    history_dir.mkdir(parents=True, exist_ok=True)
    stamp = record["created_at"].replace(":", "").replace("-", "").replace("+0000", "Z")
    name = _SAFE.sub("_", f"{stamp}-{record['request_id'][:8]}") + ".json"
    path = history_dir / name
    path.write_text(json.dumps(_masked(record), ensure_ascii=False, indent=1), encoding="utf-8")
    _prune(history_dir, keep)
    return path


def save_conversion(state: J2AState, source_name: str, via: str) -> Path | None:
    """`j2a convert`와 UI 변환 탭이 부른다. 저장에 실패해도 변환 결과는 그대로 쓰게 None."""
    with bind_request_id(state["request_id"]):
        try:
            path = save_record(build_record(state, source_name, via))
        except OSError as exc:
            log_event("history.save_failed", error=str(exc))
            return None
        log_event("history.saved", file=path.name)
        return path


def list_records(history_dir: Path | None = None) -> list[dict[str, Any]]:
    """기록을 최신순으로 돌려준다. 읽을 수 없는 파일은 건너뛴다."""
    history_dir = Path(history_dir if history_dir is not None else HISTORY_DIR)
    records = []
    for path in sorted(history_dir.glob("*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            continue
        if isinstance(data, dict) and "request_id" in data:
            records.append(data)
    return records

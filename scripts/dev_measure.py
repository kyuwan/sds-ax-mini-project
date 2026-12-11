"""개발용 샘플로 변환 통과율과 검증 오류 종류를 잰다 (T41b).

실행: uv run python scripts/dev_measure.py [--only 01 08]

- `data/dev_samples/*.Jenkinsfile`을 CLI·UI와 같은 `run_conversion`으로 변환한다(실제 Bedrock 호출).
- 시도마다의 검증 오류는 Validator가 남기는 `validation.result` 이벤트로 받아 코드로 분류한다.
- 결과는 `data/dev_samples/results/<시각>.json`(커밋하지 않음)에 저장하고 요약을 출력한다.
- 평가셋(`eval_set.json`)은 쓰지 않는다 (SERVICE.md 8절).
"""

import argparse
import json
import logging
import re
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from j2a.config import load_settings
from j2a.graph.builder import build_graph, run_conversion
from j2a.graph.nodes.validator import ACTIONLINT_TAG, CITATION_TAG
from j2a.logging_setup import EVENT_LOGGER_NAME, setup_logging
from j2a.masking import mask
from j2a.rag.manifest import ensure_index_current

SAMPLE_DIR = Path("data/dev_samples")
RESULT_DIR = SAMPLE_DIR / "results"

# 인용 오류 메시지 → 종류. 위에서부터 처음 맞는 것을 쓴다.
CITATION_KINDS = [
    ("value_mismatch", "yml의 값과 다릅니다"),
    ("run_no_evidence", "명령의 단어"),
    ("no_evidence", "인용한 줄에 값의 근거가 없습니다"),
    ("missing", "인용이 없습니다"),
    ("not_default", "기본값"),
    ("secret", "secret"),
    ("runs_on", "runs-on"),
    ("uses_not_allowed", "allowlist에 없습니다"),
]
_ACTIONLINT_KIND = re.compile(r"\[([\w-]+)\]$")
_CITATION_PATH = re.compile(r"^\[인용\]\s+([^:\s]+):")
_INDEX = re.compile(r"\[\d+\]")


def classify(error: str) -> str:
    """검증 오류 한 줄의 종류. 예: `actionlint:too_old`, `citation:no_evidence`."""
    if error.startswith(ACTIONLINT_TAG):
        if "is too old" in error:
            return "actionlint:too_old"
        m = _ACTIONLINT_KIND.search(error)
        return f"actionlint:{m.group(1) if m else 'other'}"
    if error.startswith(CITATION_TAG):
        for kind, needle in CITATION_KINDS:
            if needle in error:
                return f"citation:{kind}"
        return "citation:other"
    return "other"


def field_of(error: str) -> str | None:
    """인용 오류의 yml 필드 이름(경로 마지막 키). 예: `jobs.a.steps[1].with.name` → `with.name`."""
    m = _CITATION_PATH.match(error)
    if not m:
        return None
    keys = _INDEX.sub("", m.group(1)).split(".")
    if len(keys) >= 2 and keys[-2] in ("with", "env", "strategy", "matrix"):
        return ".".join(keys[-2:])
    return keys[-1]


class _AttemptCollector(logging.Handler):
    """Validator의 `validation.result` 이벤트를 모은다."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() == "validation.result":
            self.results.append(dict(getattr(record, "fields", {}) or {}))


def measure_one(path: Path, graph) -> dict:
    collector = _AttemptCollector()
    logger = logging.getLogger(EVENT_LOGGER_NAME)
    logger.addHandler(collector)
    started = time.perf_counter()
    try:
        state = run_conversion(path.read_text(encoding="utf-8"), graph=graph)
        crash = None
    except Exception as exc:  # 측정은 계속한다
        state, crash = {}, f"{type(exc).__name__}: {exc}"
    finally:
        logger.removeHandler(collector)
    attempts = []
    for r in collector.results:
        errors = [mask(e) for e in r.get("errors") or []]
        attempts.append(
            {
                "passed": bool(r.get("passed")),
                "errors": errors,
                "kinds": dict(Counter(classify(e) for e in errors)),
                "fields": dict(Counter(f for e in errors if (f := field_of(e)))),
            }
        )
    passed = (
        crash is None and not state.get("validation_errors") and state.get("result") is not None
    )
    return {
        "sample": path.name,
        "lines": len(path.read_text(encoding="utf-8").splitlines()),
        "passed": passed,
        "attempts": len(attempts),
        "seconds": round(time.perf_counter() - started, 1),
        "crash": mask(crash) if crash else None,
        "history": attempts,
        "final": _final(state.get("result")),
    }


def _final(result) -> dict | None:
    """마지막 변환 결과(yml과 인용). 실패 원인을 값으로 확인하려고 남긴다. 마스킹한다."""
    if result is None:
        return None
    return {
        "workflow_yaml": mask(result.workflow_yaml),
        "citations": [
            {"yaml_path": c.yaml_path, "value": mask(c.value), "source": c.source}
            for c in result.citations
        ],
    }


def summarize(rows: list[dict]) -> dict:
    first, last, fields = Counter(), Counter(), Counter()
    for row in rows:
        failed = [a for a in row["history"] if not a["passed"]]
        if failed:
            first.update(failed[0]["kinds"])
            fields.update(failed[0]["fields"])
        if not row["passed"] and failed:
            last.update(failed[-1]["kinds"])
    return {
        "samples": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "first_try_passed": sum(1 for r in rows if r["history"] and r["history"][0]["passed"]),
        "first_attempt_kinds": dict(first.most_common()),
        "final_failure_kinds": dict(last.most_common()),
        "first_attempt_fields": dict(fields.most_common(15)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", help="샘플 이름 일부로 골라 잰다 (예: 01 08)")
    args = parser.parse_args()
    settings = load_settings()
    setup_logging(settings)
    settings.require("bedrock", "actionlint")
    ensure_index_current(settings.chroma_persist_dir)

    paths = sorted(SAMPLE_DIR.glob("*.Jenkinsfile"))
    if args.only:
        paths = [p for p in paths if any(key in p.name for key in args.only)]
    graph = build_graph()
    rows = []
    for path in paths:
        row = measure_one(path, graph)
        rows.append(row)
        status = "통과" if row["passed"] else ("오류" if row["crash"] else "실패")
        errs = [len(a["errors"]) for a in row["history"]]
        print(
            f"{status} {row['sample']:<34} 시도 {row['attempts']} 오류 수 {errs} {row['seconds']}s"
        )

    summary = summarize(rows)
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = RESULT_DIR / f"{stamp}.json"
    out.write_text(
        json.dumps({"summary": summary, "samples": rows}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"저장: {out}")


if __name__ == "__main__":
    main()

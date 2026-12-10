"""실제 Bedrock·Chroma로 Converter를 한 번 실행해 결과를 확인한다 (T08).

실행: uv run python scripts/check_converter.py [Jenkinsfile 경로]
- 먼저 `uv run j2a index`로 가이드를 색인해 둔다.
- 결과는 화면과 `logs/j2a.jsonl`에 로그로 남는다. 로그는 마스킹 필터를 거친다.
"""

import logging
import sys
import uuid
from pathlib import Path

from j2a.graph.agents.converter import build_converter, build_request
from j2a.logging_setup import bind_request_id, log_event, setup_logging

DEFAULT_INPUT = Path("tests/fixtures/Jenkinsfile.min")


def main() -> None:
    setup_logging(console=True)
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_INPUT
    with bind_request_id(f"check-{uuid.uuid4()}"):
        agent = build_converter()
        out = agent.invoke({"messages": [("user", build_request(path.read_text("utf-8")))]})
        result = out.get("structured_response")
        queries = [
            tc["args"].get("query", "")
            for m in out["messages"]
            for tc in (getattr(m, "tool_calls", None) or [])
        ]
        log_event("check.guide_search", count=len(queries), queries=queries)
        if result is None:
            log_event(
                "check.converter_failed", level=logging.ERROR, reason="structured_response 없음"
            )
            sys.exit(1)
        log_event("check.workflow_yaml", yaml="\n" + result.workflow_yaml)
        for c in result.citations:
            log_event("check.citation", yaml_path=c.yaml_path, value=c.value, source=c.source)
        log_event(
            "check.report",
            todos=result.todos,
            unconverted=[u.model_dump() for u in result.unconverted],
            secrets_to_register=result.secrets_to_register,
        )


if __name__ == "__main__":
    main()

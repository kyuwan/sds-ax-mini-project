"""실제 Bedrock·Chroma로 Converter를 한 번 실행해 결과를 확인한다 (T08).

실행: uv run python scripts/check_converter.py [Jenkinsfile 경로]
- 먼저 `uv run j2a index`로 가이드를 색인해 둔다.
- 출력은 모두 마스킹을 거친다.
"""

import sys
from pathlib import Path

from j2a.graph.agents.converter import build_converter, build_request
from j2a.masking import mask

DEFAULT_INPUT = Path("tests/fixtures/Jenkinsfile.min")


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_INPUT
    agent = build_converter()
    out = agent.invoke({"messages": [("user", build_request(path.read_text("utf-8")))]})
    result = out.get("structured_response")
    tool_calls = [
        tc["args"].get("query", "")
        for m in out["messages"]
        for tc in (getattr(m, "tool_calls", None) or [])
    ]
    print(f"가이드 검색 {len(tool_calls)}회: {mask(str(tool_calls))}")
    if result is None:
        print("[실패] structured_response 없음")
        sys.exit(1)
    print("=== workflow_yaml ===")
    print(mask(result.workflow_yaml))
    print("=== citations ===")
    for c in result.citations:
        print(mask(f"{c.yaml_path} = {c.value!r}  ← {c.source}"))
    print(mask(f"todos: {result.todos}"))
    print(mask(f"unconverted: {result.unconverted}"))
    print(mask(f"secrets_to_register: {result.secrets_to_register}"))


if __name__ == "__main__":
    main()

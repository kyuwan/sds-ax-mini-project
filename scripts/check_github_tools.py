"""`github-mcp-server`가 실제로 등록한 tool 이름을 확인한다 (SERVICE.md 4.2절).

실행: uv run python scripts/check_github_tools.py
- `.env`의 GitHub 설정으로 서버를 `--tools`로 띄우고 `tools/list` 결과를 출력한다.
- 등록된 이름이 allowlist 8개와 정확히 같아야 통과다. GitHub에 쓰는 호출은 하지 않는다.
- 서버 버전을 바꾸면 다시 실행한다.
"""

import sys

from j2a.logging_setup import setup_logging
from j2a.tools.github_mcp import ALLOWED_GITHUB_TOOLS, GitHubMCP


def main() -> int:
    setup_logging()
    client = GitHubMCP(scope=ALLOWED_GITHUB_TOOLS)
    names = sorted(client.server_tool_names())
    expected = sorted(ALLOWED_GITHUB_TOOLS)
    print(f"서버 등록 tool {len(names)}개:")
    for name in names:
        print(f"  - {name}")
    missing = [n for n in expected if n not in names]
    extra = [n for n in names if n not in expected]
    if missing:
        print(f"빠진 tool: {', '.join(missing)}")
    if extra:
        print(f"allowlist 밖 tool: {', '.join(extra)}")
    ok = not missing and not extra
    print("통과" if ok else "실패")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

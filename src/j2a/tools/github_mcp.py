"""GitHub MCP 연결 (SERVICE.md 4.2절).

`github-mcp-server`를 stdio로 실행하고 `langchain-mcp-adapters`로 tool을 불러온다.
allowlist는 세 겹으로 지킨다.
1. 코드에 고정한 8개 이름(`ALLOWED_GITHUB_TOOLS`) 밖의 이름이 `.env`의 `GITHUB_TOOLS`에 있으면
   설정 오류로 멈춘다. `.env`만 고쳐 merge·삭제 tool을 켤 수 없게 하기 위해서다.
2. 서버를 `--tools`로 실행해 목록에 있는 tool만 서버에 등록되게 한다.
3. 서버가 돌려준 tool을 이름으로 한 번 더 거르고, 호출할 때도 노드 범위(`scope`) 밖이면 거부한다.

GitHub tool은 코드 노드만 쓴다. LLM 서브 에이전트(Converter, QA)에는 넘기지 않는다.
- Human Review는 `REVIEW_READ_TOOLS`, PR Publisher는 `PUBLISH_TOOLS` 범위로 클라이언트를 만든다.
- 그래프 노드가 동기라서 `call()`은 호출 한 번마다 세션을 열고 닫는다(`asyncio.run`).
  PR 하나에 호출이 몇 번뿐이고, 상시 세션보다 단순하며 Streamlit 스레드에서도 안전하다.
- 결과와 오류 문자열은 마스킹해서 돌려준다. 로그에는 tool 이름·인자 키·성공 여부·시간만 남긴다.
"""

import asyncio
import logging
import tempfile
import time
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from typing import Any, Protocol

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.sessions import StdioConnection
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client

from j2a.config import ConfigError, Settings, load_settings
from j2a.logging_setup import log_event
from j2a.masking import mask

# Human Review가 승인 화면을 만들 때만 쓰는 읽기 tool
REVIEW_READ_TOOLS: tuple[str, ...] = ("list_branches", "get_file_contents")
# PR Publisher가 승인 후에만 쓰는 쓰기 tool
PUBLISH_WRITE_TOOLS: tuple[str, ...] = (
    "create_branch",
    "create_or_update_file",
    "create_pull_request",
)
# PR Publisher가 만든 PR과 워크플로 실행 상태를 조회하는 읽기 tool (선택)
PUBLISH_READ_TOOLS: tuple[str, ...] = ("pull_request_read", "actions_list", "actions_get")
PUBLISH_TOOLS: tuple[str, ...] = PUBLISH_WRITE_TOOLS + PUBLISH_READ_TOOLS

# github-mcp-server v2.3.0 기준 8개. merge·삭제·설정 변경 tool은 넣지 않는다.
ALLOWED_GITHUB_TOOLS: tuple[str, ...] = REVIEW_READ_TOOLS + PUBLISH_TOOLS


class GitHubToolDenied(RuntimeError):
    """allowlist나 노드 범위 밖의 tool을 부르려 할 때 발생한다."""


class GitHubToolError(RuntimeError):
    """GitHub tool 호출이 실패했을 때 발생한다. 메시지는 마스킹되어 있다."""


class GitHubClient(Protocol):
    """노드가 쓰는 GitHub 호출 인터페이스. 테스트와 평가에서는 가짜 객체로 바꾼다."""

    def tool_names(self) -> list[str]: ...

    def call(self, name: str, args: dict[str, Any]) -> str: ...


def check_tool_names(names: Iterable[str]) -> tuple[str, ...]:
    """`GITHUB_TOOLS` 값이 allowlist 안에만 있는지 확인한다. 밖의 이름이 있으면 ConfigError."""
    names = tuple(dict.fromkeys(n.strip() for n in names if n.strip()))
    if not names:
        raise ConfigError("GITHUB_TOOLS가 비어 있습니다. .env.example을 참고하세요.")
    outside = [n for n in names if n not in ALLOWED_GITHUB_TOOLS]
    if outside:
        raise ConfigError(
            f"GITHUB_TOOLS에 허용되지 않은 tool이 있습니다: {', '.join(outside)}. "
            f"허용 목록: {', '.join(ALLOWED_GITHUB_TOOLS)}"
        )
    return names


def filter_tools(tools: Iterable[BaseTool], allowed: Iterable[str]) -> list[BaseTool]:
    """이름이 `allowed`에 있는 tool만 남긴다. 걸러 낸 이름은 로그로 남긴다."""
    allowed = set(allowed)
    kept = [t for t in tools if t.name in allowed]
    dropped = sorted(t.name for t in tools if t.name not in allowed)
    if dropped:
        log_event("github.tools_dropped", names=dropped)
    return kept


def server_connection(settings: Settings, names: Iterable[str]) -> StdioConnection:
    """`github-mcp-server stdio --tools=...` 실행 설정을 만든다.

    하위 프로세스에는 기본 OS 환경 변수에 토큰과 `GITHUB_HOST`만 더해 넘긴다.
    부모 환경의 `GITHUB_TOOLSETS` 등이 `--tools`를 넓히지 못하게 하기 위해서다.
    """
    env = get_default_environment()
    env["GITHUB_PERSONAL_ACCESS_TOKEN"] = settings.github_personal_access_token or ""
    if settings.github_host:
        env["GITHUB_HOST"] = settings.github_host
    return {
        "transport": "stdio",
        "command": settings.github_mcp_server_path or "",
        "args": ["stdio", f"--tools={','.join(names)}"],
        "env": env,
    }


SERVER_LOG_TAIL = 1000


@asynccontextmanager
async def open_session(connection: StdioConnection) -> AsyncIterator[ClientSession]:
    """서버를 띄워 초기화한 세션을 연다.

    서버 자체 로그(stderr)는 마스킹을 거치지 않으므로 화면에 내보내지 않고 임시 파일로 받는다.
    실패했을 때만 끝부분을 우리 로그(마스킹 필터 적용)에 남긴다.
    """
    params = StdioServerParameters(
        command=connection["command"], args=connection["args"], env=connection.get("env")
    )
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as errlog:
        try:
            async with (
                stdio_client(params, errlog=errlog) as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                yield session
        except BaseException:
            errlog.flush()
            errlog.seek(0)
            tail = errlog.read()[-SERVER_LOG_TAIL:]
            if tail.strip():
                log_event("github.server_stderr", level=logging.WARNING, tail=tail)
            raise


def _content_text(content: Any) -> str:
    """tool 결과(문자열 또는 콘텐츠 블록 목록)를 텍스트 하나로 합친다."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return str(content)


def _root_cause(exc: BaseException) -> BaseException:
    """세션 TaskGroup이 감싼 예외 묶음에서 실제 오류(tool 오류 메시지)를 꺼낸다."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


class GitHubMCP:
    """`github-mcp-server` 클라이언트. `scope`로 부를 수 있는 tool을 좁힌다."""

    def __init__(self, scope: Iterable[str], settings: Settings | None = None) -> None:
        settings = settings or load_settings()
        settings.require("github")
        self._settings = settings
        self._server_names = check_tool_names(settings.github_tools)
        scope = tuple(scope)
        outside = [n for n in scope if n not in ALLOWED_GITHUB_TOOLS]
        if outside:
            raise GitHubToolDenied(f"허용되지 않은 tool 범위입니다: {', '.join(outside)}")
        self.scope = tuple(n for n in scope if n in self._server_names)

    def _connection(self) -> StdioConnection:
        return server_connection(self._settings, self._server_names)

    async def _server_tools(self, session) -> list[BaseTool]:
        return await load_mcp_tools(session, handle_tool_errors=False)

    async def _list_server_names(self) -> list[str]:
        async with open_session(self._connection()) as session:
            return [t.name for t in await self._server_tools(session)]

    def server_tool_names(self) -> list[str]:
        """서버가 등록한 tool 이름 전부 (거르기 전). 실제 `tools/list` 확인에 쓴다."""
        return asyncio.run(self._list_server_names())

    def tool_names(self) -> list[str]:
        """서버에 등록된 tool 중 이 클라이언트 범위 안의 이름."""
        return [n for n in self.server_tool_names() if n in self.scope]

    async def _call(self, name: str, args: dict[str, Any]) -> str:
        async with open_session(self._connection()) as session:
            tools = filter_tools(await self._server_tools(session), self.scope)
            tool = next((t for t in tools if t.name == name), None)
            if tool is None:
                raise GitHubToolError(f"서버에 등록되지 않은 tool입니다: {name}")
            return _content_text(await tool.ainvoke(args))

    def call(self, name: str, args: dict[str, Any]) -> str:
        """tool 하나를 호출해 마스킹한 텍스트 결과를 돌려준다. 범위 밖 이름이면 GitHubToolDenied."""
        if name not in self.scope:
            log_event("github.call_denied", tool=name)
            raise GitHubToolDenied(f"이 단계에서 쓸 수 없는 GitHub tool입니다: {name}")
        started = time.monotonic()
        try:
            result = asyncio.run(self._call(name, args))
        except GitHubToolDenied:
            raise
        except Exception as exc:
            cause = _root_cause(exc)
            log_event(
                "github.call",
                tool=name,
                arg_keys=sorted(args),
                ok=False,
                error=type(cause).__name__,
                ms=round((time.monotonic() - started) * 1000),
            )
            raise GitHubToolError(mask(f"GitHub tool `{name}` 호출 실패: {cause}")) from exc
        log_event(
            "github.call",
            tool=name,
            arg_keys=sorted(args),
            ok=True,
            ms=round((time.monotonic() - started) * 1000),
        )
        return mask(result)

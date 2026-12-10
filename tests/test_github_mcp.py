"""GitHub MCP 연결과 allowlist 필터 테스트. 실제 서버 대신 가짜 세션과 tool을 쓴다."""

from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from langchain_core.tools import StructuredTool

from j2a.config import ConfigError, load_settings
from j2a.tools import github_mcp
from j2a.tools.github_mcp import (
    ALLOWED_GITHUB_TOOLS,
    PUBLISH_TOOLS,
    PUBLISH_WRITE_TOOLS,
    REVIEW_READ_TOOLS,
    GitHubMCP,
    GitHubToolDenied,
    GitHubToolError,
    check_tool_names,
    filter_tools,
    server_connection,
)

# 실제 값처럼 보이지 않는 가짜 토큰
FAKE_TOKEN = "test-github-token-value"


def make_settings(tools=ALLOWED_GITHUB_TOOLS, host=None):
    base = load_settings(env_file="missing.env", environ={})
    return replace(
        base,
        github_personal_access_token=FAKE_TOKEN,
        github_tools=tuple(tools),
        github_host=host,
        github_mcp_server_path="bin/github-mcp-server",
    )


def fake_tool(name, calls, result="ok", error=None):
    async def run(**kwargs):
        calls.append((name, kwargs))
        if error:
            raise RuntimeError(error)
        return result

    # 실제 MCP tool처럼 JSON 스키마(dict)를 둬서 인자를 그대로 넘긴다
    schema = {"type": "object", "properties": {}, "additionalProperties": True}
    return StructuredTool(name=name, description=name, args_schema=schema, coroutine=run)


@pytest.fixture
def fake_server(monkeypatch):
    """서버가 `names`의 tool을 등록한 것처럼 꾸민다. 연결 설정과 호출 기록을 모은다."""
    state = {"names": list(ALLOWED_GITHUB_TOOLS) + ["merge_pull_request"], "calls": []}
    state["connections"] = []
    state["errors"] = {}
    state["results"] = {}

    @asynccontextmanager
    async def create_session(connection, **_):
        state["connections"].append(connection)

        class Session:
            async def initialize(self):
                return None

        yield Session()

    async def load_tools(session, **_):
        return [
            fake_tool(n, state["calls"], state["results"].get(n, "ok"), state["errors"].get(n))
            for n in state["names"]
        ]

    monkeypatch.setattr(github_mcp, "create_session", create_session)
    monkeypatch.setattr(github_mcp, "load_mcp_tools", load_tools)
    return state


def test_allowlist_has_eight_tools_without_merge_or_delete():
    assert len(ALLOWED_GITHUB_TOOLS) == 8
    assert set(REVIEW_READ_TOOLS) | set(PUBLISH_TOOLS) == set(ALLOWED_GITHUB_TOOLS)
    assert not any("merge" in n or "delete" in n for n in ALLOWED_GITHUB_TOOLS)


def test_check_tool_names_rejects_outside_names():
    with pytest.raises(ConfigError, match="merge_pull_request"):
        check_tool_names([*ALLOWED_GITHUB_TOOLS, "merge_pull_request"])


def test_check_tool_names_rejects_empty():
    with pytest.raises(ConfigError, match="비어"):
        check_tool_names([" ", ""])


def test_client_fails_when_env_tools_include_outside_name():
    settings = make_settings(tools=[*ALLOWED_GITHUB_TOOLS, "delete_file"])
    with pytest.raises(ConfigError, match="delete_file"):
        GitHubMCP(REVIEW_READ_TOOLS, settings)


def test_client_requires_github_settings():
    settings = replace(make_settings(), github_personal_access_token=None)
    with pytest.raises(ConfigError, match="GITHUB_PERSONAL_ACCESS_TOKEN"):
        GitHubMCP(REVIEW_READ_TOOLS, settings)


def test_scope_outside_allowlist_is_denied():
    with pytest.raises(GitHubToolDenied, match="merge_pull_request"):
        GitHubMCP(["merge_pull_request"], make_settings())


def test_filter_tools_drops_names_outside_allowlist():
    calls = []
    tools = [fake_tool(n, calls) for n in ("list_branches", "merge_pull_request", "delete_file")]
    kept = filter_tools(tools, ALLOWED_GITHUB_TOOLS)
    assert [t.name for t in kept] == ["list_branches"]


def test_server_runs_with_tools_flag_and_minimal_env(monkeypatch):
    monkeypatch.setenv("GITHUB_TOOLSETS", "all")
    conn = server_connection(make_settings(host="ghe.example.com"), ALLOWED_GITHUB_TOOLS)
    assert conn["transport"] == "stdio"
    assert conn["command"] == "bin/github-mcp-server"
    assert conn["args"] == ["stdio", f"--tools={','.join(ALLOWED_GITHUB_TOOLS)}"]
    assert conn["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == FAKE_TOKEN
    assert conn["env"]["GITHUB_HOST"] == "ghe.example.com"
    assert "GITHUB_TOOLSETS" not in conn["env"]


def test_tool_names_are_filtered_by_scope(fake_server):
    review = GitHubMCP(REVIEW_READ_TOOLS, make_settings())
    assert review.tool_names() == list(REVIEW_READ_TOOLS)
    assert "merge_pull_request" in review.server_tool_names()


def test_scope_is_limited_to_env_tools(fake_server):
    client = GitHubMCP(PUBLISH_TOOLS, make_settings(tools=PUBLISH_WRITE_TOOLS))
    assert client.scope == PUBLISH_WRITE_TOOLS
    with pytest.raises(GitHubToolDenied):
        client.call("pull_request_read", {})
    assert fake_server["connections"] == []


def test_review_client_cannot_call_write_tools(fake_server):
    review = GitHubMCP(REVIEW_READ_TOOLS, make_settings())
    for name in PUBLISH_WRITE_TOOLS:
        with pytest.raises(GitHubToolDenied):
            review.call(name, {"owner": "o", "repo": "r"})
    assert fake_server["calls"] == []
    assert fake_server["connections"] == []


def test_call_outside_allowlist_is_denied_even_if_server_has_it(fake_server):
    client = GitHubMCP(ALLOWED_GITHUB_TOOLS, make_settings())
    with pytest.raises(GitHubToolDenied):
        client.call("merge_pull_request", {"pullNumber": 1})
    assert fake_server["calls"] == []


def test_call_passes_args_and_masks_result(fake_server):
    fake_server["results"]["list_branches"] = f"main\ntoken={FAKE_TOKEN}"
    client = GitHubMCP(REVIEW_READ_TOOLS, make_settings())
    result = client.call("list_branches", {"owner": "o", "repo": "r"})
    assert fake_server["calls"] == [("list_branches", {"owner": "o", "repo": "r"})]
    assert result.startswith("main")
    assert FAKE_TOKEN not in result


def test_call_error_is_masked(fake_server):
    fake_server["errors"]["get_file_contents"] = f"bad credentials token={FAKE_TOKEN}"
    client = GitHubMCP(REVIEW_READ_TOOLS, make_settings())
    with pytest.raises(GitHubToolError) as info:
        client.call("get_file_contents", {"owner": "o", "repo": "r", "path": "x"})
    assert "get_file_contents" in str(info.value)
    assert FAKE_TOKEN not in str(info.value)


def test_call_fails_when_server_did_not_register_tool(fake_server):
    fake_server["names"] = ["get_file_contents"]
    client = GitHubMCP(REVIEW_READ_TOOLS, make_settings())
    with pytest.raises(GitHubToolError, match="등록되지 않은"):
        client.call("list_branches", {"owner": "o", "repo": "r"})


def test_call_error_unwraps_exception_group(fake_server, monkeypatch):
    async def failing(self, name, args):
        raise ExceptionGroup(
            "unhandled errors in a TaskGroup", [RuntimeError("file does not exist")]
        )

    monkeypatch.setattr(GitHubMCP, "_call", failing)
    client = GitHubMCP(REVIEW_READ_TOOLS, make_settings())
    with pytest.raises(GitHubToolError, match="file does not exist"):
        client.call("get_file_contents", {"owner": "o", "repo": "r", "path": "x"})

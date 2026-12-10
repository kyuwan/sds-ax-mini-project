"""테스트 공용 가짜 객체."""

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel


class FakeAgentModel(GenericFakeChatModel):
    """정해진 응답을 차례로 돌려주는 가짜 채팅 모델. 받은 메시지와 bind 인자를 기록한다.

    `bind_tools`가 자기 자신을 돌려주므로 `create_agent` + ProviderStrategy 흐름을 그대로 돌릴 수
    있다(ProviderStrategy는 응답 본문 JSON을 파싱한다).
    """

    seen: list = []
    bound: dict = {}

    def bind_tools(self, tools, **kwargs):
        self.bound.update({"tools": [t.name for t in tools], **kwargs})
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def fake_agent_model(responses) -> FakeAgentModel:
    return FakeAgentModel(messages=iter(responses), seen=[], bound={})


class FakeGuardModel:
    """`with_structured_output`만 흉내 낸다. 받은 스키마·방식·메시지를 기록한다."""

    def __init__(self, reply):
        self.reply = reply
        self.schema = None
        self.method = None
        self.seen: list = []

    def with_structured_output(self, schema, method=None):
        self.schema, self.method = schema, method
        return self

    def invoke(self, messages):
        self.seen.append(messages)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class FakeGitHub:
    """GitHub MCP 가짜. 모든 호출을 순서대로 기록하고 저장소 상태를 흉내 낸다.

    `client(scope)`로 노드별 범위를 가진 클라이언트를 만든다. 범위 밖 호출은 실제 클라이언트처럼
    GitHubToolDenied로 거부하고 기록하지 않는다. 평가(pr 케이스)에서도 쓴다.
    """

    def __init__(self, branches=("main",), files=None, fail=None):
        self.branches = list(branches)
        self.files = dict(files or {})  # (base, path) → blob sha
        self.fail = dict(fail or {})  # tool 이름 → 오류 메시지
        self.calls: list[tuple[str, dict]] = []

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def client(self, scope):
        return _ScopedFakeGitHub(self, tuple(scope))

    def handle(self, name, args):
        import json

        from j2a.tools.github_mcp import GitHubToolError

        self.calls.append((name, dict(args)))
        if name in self.fail:
            raise GitHubToolError(f"GitHub tool `{name}` 호출 실패: {self.fail[name]}")
        if name == "list_branches":
            per, page = args.get("perPage", 30), args.get("page", 1)
            items = self.branches[(page - 1) * per : page * per]
            return json.dumps([{"name": b, "protected": False} for b in items])
        if name == "get_file_contents":
            base = args["ref"].removeprefix("refs/heads/")
            sha = self.files.get((base, args["path"]))
            if sha is None:
                raise GitHubToolError(
                    "GitHub tool `get_file_contents` 호출 실패: Failed to get file contents. "
                    "The path does not point to a file or directory, "
                    "or the file does not exist in the repository."
                )
            return f"successfully downloaded text file (SHA: {sha})\nname: old\n"
        if name == "create_branch":
            self.branches.append(args["branch"])
            return json.dumps({"ref": f"refs/heads/{args['branch']}"})
        if name == "create_or_update_file":
            return json.dumps({"commit": {"sha": "c" * 40}})
        if name == "create_pull_request":
            return json.dumps(
                {"id": "1", "url": f"https://github.com/{args['owner']}/{args['repo']}/pull/7"}
            )
        return "{}"


class _ScopedFakeGitHub:
    def __init__(self, server: FakeGitHub, scope: tuple[str, ...]):
        self.server = server
        self.scope = scope

    def tool_names(self):
        return list(self.scope)

    def call(self, name, args):
        from j2a.tools.github_mcp import GitHubToolDenied

        if name not in self.scope:
            raise GitHubToolDenied(f"이 단계에서 쓸 수 없는 GitHub tool입니다: {name}")
        return self.server.handle(name, args)

"""테스트 공용 가짜 객체."""

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage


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

    def with_structured_output(self, schema, method=None, include_raw=False):
        self.schema, self.method, self.include_raw = schema, method, include_raw
        return self

    def invoke(self, messages):
        self.seen.append(messages)
        if isinstance(self.reply, Exception):
            raise self.reply
        if self.include_raw:
            raw = AIMessage(
                content="",
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )
            return {"raw": raw, "parsed": self.reply, "parsing_error": None}
        return self.reply


from j2a.evaluation.fake_github import FakeGitHub, _ScopedFakeGitHub  # noqa: E402, F401

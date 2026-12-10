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

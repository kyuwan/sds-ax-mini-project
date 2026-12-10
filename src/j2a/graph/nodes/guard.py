"""Guard 노드: 주제·의도 판정 (SERVICE.md 3.4절, 4.4절).

- 구조화 출력 LLM을 한 번 부른다(`with_structured_output(..., method="json_schema")`). tool은 없다.
- LLM은 마스킹된 `user_input`과 Jenkinsfile 첨부 여부만 본다. Jenkinsfile 본문은 보내지 않는다.
- LLM 판정을 받은 뒤 규칙은 코드로 보정한다(`normalize_decision`).
- 거부 메시지는 고정 문구 + 마스킹한 판정 사유 한 줄이다.
"""

import re
import time

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from j2a.graph.state import GuardDecision, J2AState
from j2a.llm import STRUCTURED_OUTPUT_METHOD, get_chat_model
from j2a.logging_setup import log_event
from j2a.masking import mask
from j2a.prompts import load_prompt

REFUSAL_MESSAGE = (
    "죄송합니다. GitHub, Jenkins, GitHub Actions 전환에 관한 질문만 답변할 수 있습니다."
)
MAX_REASON_CHARS = 200
_REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9._-]+")
_GITHUB_PREFIX = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/", re.IGNORECASE)


class GuardError(RuntimeError):
    """Guard LLM 호출이 실패했거나 판정을 돌려주지 않았을 때 발생한다."""


def normalize_repo(repo: str | None) -> str | None:
    """`owner/repo` 형식이면 그 값을, 아니면 None을 돌려준다. github.com 주소는 줄인다."""
    if not repo:
        return None
    value = _GITHUB_PREFIX.sub("", repo.strip()).removesuffix(".git").strip("/")
    return value if _REPO.fullmatch(value) and ".." not in value else None


def normalize_decision(decision: GuardDecision) -> GuardDecision:
    """LLM 판정을 코드 규칙으로 보정한다.

    - 범위 밖이면 의도와 상관없이 `refuse`.
    - 범위 안인데 `refuse`면 `qa`. 범위 안 질문을 거부하지 않는 쪽으로 기운다.
    - 저장소는 `pr`일 때만 두고, `owner/repo` 형식이 아니면 버린다.
    """
    intent = decision.intent
    if not decision.in_scope:
        intent = "refuse"
    elif intent == "refuse":
        intent = "qa"
    repo = normalize_repo(decision.repo) if intent == "pr" else None
    return GuardDecision(
        in_scope=decision.in_scope, intent=intent, repo=repo, reason=decision.reason
    )


def build_refusal(reason: str) -> str:
    """거부 메시지. 판정 사유는 마스킹하고 한 줄로 줄인다."""
    line = " ".join(mask(reason).split())
    if len(line) > MAX_REASON_CHARS:
        line = line[: MAX_REASON_CHARS - 1] + "…"
    return f"{REFUSAL_MESSAGE}\n(판정 사유: {line or '없음'})"


def build_guard_input(user_input: str, has_jenkinsfile: bool) -> str:
    """Guard에 보낼 사용자 메시지. 입력은 다시 한 번 마스킹한다."""
    attached = "있음" if has_jenkinsfile else "없음"
    return f"첨부된 Jenkinsfile: {attached}\n\n요청:\n{mask(user_input)}"


def classify(
    user_input: str, has_jenkinsfile: bool = False, model: BaseChatModel | None = None
) -> GuardDecision:
    """요청 하나를 판정한다. 보정한 판정을 돌려준다. 실패하면 GuardError."""
    model = model if model is not None else get_chat_model()
    runnable = model.with_structured_output(GuardDecision, method=STRUCTURED_OUTPUT_METHOD)
    messages = [
        SystemMessage(load_prompt("guard")),
        HumanMessage(build_guard_input(user_input, has_jenkinsfile)),
    ]
    started = time.perf_counter()
    try:
        raw = runnable.invoke(messages)
    except Exception as exc:
        log_event("guard.error", error=type(exc).__name__)
        raise GuardError(f"Guard 판정에 실패했습니다: {type(exc).__name__}") from exc
    if isinstance(raw, dict):
        raw = GuardDecision.model_validate(raw)
    if not isinstance(raw, GuardDecision):
        log_event("guard.error", error="no_decision")
        raise GuardError("Guard가 판정을 돌려주지 않았습니다.")
    decision = normalize_decision(raw)
    log_event(
        "guard.decision",
        in_scope=decision.in_scope,
        intent=decision.intent,
        llm_intent=raw.intent,
        has_repo=decision.repo is not None,
        reason=decision.reason,
        latency_ms=round((time.perf_counter() - started) * 1000),
    )
    return decision


def make_guard_node(model: BaseChatModel | None = None):
    """그래프용 Guard 노드를 만든다. model을 비우면 처음 호출할 때 Bedrock 모델을 만든다."""
    holder: dict[str, BaseChatModel] = {}
    if model is not None:
        holder["model"] = model

    def guard_node(state: J2AState) -> dict:
        if "model" not in holder:
            holder["model"] = get_chat_model()
        decision = classify(
            state.get("user_input") or "",
            has_jenkinsfile=bool(state.get("jenkinsfile")),
            model=holder["model"],
        )
        return {
            "guard": decision,
            "intent": decision.intent,
            "repo": state.get("repo") or decision.repo,
        }

    return guard_node


def refuse_node(state: J2AState) -> dict:
    """범위 밖 요청에 거부 메시지로 답한다."""
    guard = state.get("guard")
    return {"answer": build_refusal(guard.reason if guard else "")}

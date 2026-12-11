"""유형별 판정 함수 조립. CLI와 같은 그래프·함수를 쓴다 (실제 LLM 호출)."""

from collections.abc import Iterable
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from j2a.evaluation.conversion import make_conversion_judge
from j2a.evaluation.pr import make_pr_judge
from j2a.evaluation.qa import make_llm_judge, make_qa_judge
from j2a.evaluation.runner import Judge
from j2a.evaluation.scope import make_scope_judge
from j2a.graph.builder import build_graph, run_conversion, run_request
from j2a.graph.checkpoint import make_serializer
from j2a.tools.github_mcp import PUBLISH_TOOLS, REVIEW_READ_TOOLS

# 유형 → 필요한 설정 묶음 (config.Settings.require)
REQUIRES = {
    "conversion": ("bedrock", "actionlint"),
    "refusal": ("bedrock", "actionlint"),
    "in_scope_edge": ("bedrock", "actionlint"),
    "pr": ("bedrock", "actionlint"),  # GitHub는 가짜(FakeGitHub)라 github 설정이 필요 없다
    "qa": ("bedrock",),
}


def _pr_graph(gh):
    """케이스 실행마다 새 가짜 GitHub과 메모리 checkpointer로 그래프를 만든다.

    역직렬화 허용 목록은 서비스와 같은 설정(상태 모델만)을 쓴다.
    """
    return build_graph(
        checkpointer=InMemorySaver(serde=make_serializer()),
        github_review=gh.client(REVIEW_READ_TOOLS),
        github_publish=gh.client(PUBLISH_TOOLS),
    )


def build_judges(
    types: Iterable[str], log_dir: Path, cases: list[dict] | None = None
) -> dict[str, Judge]:
    """고른 유형의 판정 함수만 만든다. 지원하지 않는 유형은 넣지 않는다."""
    types = set(types)
    graph = build_graph()
    judges: dict[str, Judge] = {}
    if "conversion" in types:
        judges["conversion"] = make_conversion_judge(
            lambda jf: run_conversion(jf, graph=graph), log_dir
        )
    scope = make_scope_judge(lambda q: run_request(q, graph=graph))
    for t in ("refusal", "in_scope_edge"):
        if t in types:
            judges[t] = scope
    if "qa" in types:
        judges["qa"] = make_qa_judge(lambda q: run_request(q, graph=graph), make_llm_judge())
    if "pr" in types:
        # pr 케이스는 conversion 케이스의 Jenkinsfile을 가져다 쓴다(`jenkinsfile_from`)
        judges["pr"] = make_pr_judge(cases or [], _pr_graph)
    return judges

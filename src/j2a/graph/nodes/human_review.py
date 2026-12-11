"""Human Review (SERVICE.md 3.2·4.4절).

`interrupt()`로 멈췄다 이어 가면 노드가 처음부터 다시 실행된다. 그래서 GitHub 읽기와 멈춤을
두 노드로 나눈다. 둘 다 명세의 Human Review 역할이다.
- review_prepare: GitHub 읽기 tool 2개(`list_branches`, `get_file_contents`)로 base 브랜치와
  새 브랜치 이름 중복, base의 기존 파일을 확인한다. 쓰기 tool은 받지 않는다.
- human_review: 승인 화면 데이터(모두 마스킹)를 `interrupt()`로 내보내고 결정을 받는다.
  결정은 코드로 검사한다. 자동 승인 경로는 없다.
  - approve: 화면에서 본 yml 해시(`yaml_sha256`)가 지금 yml과 같아야 하고, 수정 검증 오류가
    없어야 하며, 기존 파일이 있으면 덮어쓰기 확인(`confirm_overwrite`)이 있어야 한다.
  - edit: 제목·본문·yml·이름을 고친다. yml을 고치면 수정 검증(review_validator)으로,
    이름을 바꾸면 review_prepare로 다시 간다. `attempts`는 늘리지 않는다.
  - reject: GitHub를 부르지 않고 끝낸다.
"""

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from langgraph.graph import END
from langgraph.types import Command, interrupt

from j2a.graph.nodes.report import build_report
from j2a.graph.state import J2AState, PRTarget, ReviewDecision
from j2a.logging_setup import log_event
from j2a.masking import mask
from j2a.naming import InvalidName, branch_name, default_pr_title, normalize_name, workflow_path
from j2a.tools.github_mcp import REVIEW_READ_TOOLS, GitHubClient, GitHubMCP, GitHubToolError

DEFAULT_BASE = "main"
DECISIONS = ("approve", "edit", "reject")
PER_PAGE = 100
MAX_PAGES = 50
# get_file_contents가 파일이 없을 때 내는 오류 문구 (github-mcp-server v2.3.0에서 확인)
FILE_MISSING_TEXT = "does not exist"
_BLOB_SHA = re.compile(r"\(SHA: ([0-9a-f]{40})\)")

REJECTED_MESSAGE = "PR을 만들지 않고 끝냈습니다. yml과 보고서는 변환 기록(history/)에 남깁니다."
NO_CHANGE_NOTICE = "고친 내용이 없습니다. 제목, 본문, yml, 이름 중 하나를 고치세요."


# --- 승인 화면 데이터 -------------------------------------------------------------


def committed_yaml(state: J2AState) -> str:
    """커밋할 yml. 화면에 보이는 것과 같은 마스킹된 텍스트다."""
    result = state.get("result")
    return mask(result.workflow_yaml) if result is not None else ""


def yaml_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_repo(repo: str) -> tuple[str, str]:
    owner, _, name = repo.partition("/")
    return owner, name


def pr_title(state: J2AState) -> str:
    """사람이 고친 제목이 있으면 그것, 없으면 기본값."""
    if state.get("pr_title"):
        return mask(state["pr_title"])
    target = state.get("pr_target")
    return default_pr_title(target["name"] if target else normalize_name(state.get("pr_name")))


def build_pr_body(state: J2AState) -> str:
    """PR 본문 기본값: 변환 보고서와 요청 정보."""
    lines = [
        build_report(state),
        "",
        "---",
        f"J2A가 만든 PR입니다. 요청 ID: `{state['request_id']}`",
        "사람이 승인 화면에서 확인한 뒤 만들었습니다. merge는 사람이 합니다.",
    ]
    return mask("\n".join(lines))


def pr_body(state: J2AState) -> str:
    """사람이 고친 본문이 있으면 그것, 없으면 기본값."""
    return mask(state["pr_body"]) if state.get("pr_body") else build_pr_body(state)


def build_review_view(state: J2AState) -> dict[str, Any]:
    """승인 화면 데이터 (SERVICE.md 3.2절). 텍스트는 모두 마스킹되어 있다."""
    target = state.get("pr_target") or {}
    yml = committed_yaml(state)
    return {
        "request_id": state["request_id"],
        "repo": state.get("repo"),
        "base": target.get("base"),
        "branch": target.get("branch"),
        "path": target.get("path"),
        "name": target.get("name"),
        "overwrite": target.get("existing_sha") is not None,
        "yaml": yml,
        "yaml_sha256": yaml_sha256(yml),
        "report": build_report(state),
        "title": pr_title(state),
        "body": pr_body(state),
        "edit_errors": [mask(e) for e in state.get("edit_errors") or []],
        "edited_paths": list(state.get("edited_paths") or []),
        "notice": mask(state["review_notice"]) if state.get("review_notice") else None,
        "citations": _view_citations(state),
    }


def _view_citations(state: J2AState) -> list[dict[str, str]]:
    """UI yml 표의 줄별 근거용 인용 (마스킹)."""
    result = state.get("result")
    if result is None:
        return []
    return [
        {"yaml_path": mask(c.yaml_path), "value": mask(c.value), "source": mask(c.source)}
        for c in result.citations
    ]


# --- 결정 만들기 (CLI `j2a pr`·`j2a resume`과 UI가 함께 쓴다) -------------------
# 만든 결정은 Human Review 노드가 코드로 다시 검사한다(apply_decision).


def approve_decision(view: dict[str, Any], reviewer: str, confirm_overwrite: bool = False) -> dict:
    """화면에서 본 yml 해시에 묶인 승인. 기존 파일이 있으면 덮어쓰기 확인을 함께 넣는다."""
    decision = {"decision": "approve", "reviewer": reviewer, "yaml_sha256": view["yaml_sha256"]}
    if view["overwrite"] and confirm_overwrite:
        decision["confirm_overwrite"] = True
    return decision


def edit_decision(reviewer: str, **fields: str) -> dict:
    """수정 결정. fields: yaml, title, body, name 중 고친 것."""
    allowed = {k: v for k, v in fields.items() if k in ("yaml", "title", "body", "name")}
    return {"decision": "edit", "reviewer": reviewer, **allowed}


def reject_decision(reviewer: str) -> dict:
    return {"decision": "reject", "reviewer": reviewer}


# --- review_prepare: GitHub 읽기 ---------------------------------------------------


def list_all_branches(github: GitHubClient, owner: str, repo: str) -> set[str]:
    """`list_branches`를 페이지 끝까지 읽어 브랜치 이름을 모은다."""
    names: set[str] = set()
    for page in range(1, MAX_PAGES + 1):
        text = github.call(
            "list_branches", {"owner": owner, "repo": repo, "perPage": PER_PAGE, "page": page}
        )
        try:
            items = json.loads(text)
        except json.JSONDecodeError as exc:
            raise GitHubToolError("브랜치 목록을 읽지 못했습니다.") from exc
        names.update(i["name"] for i in items if isinstance(i, dict) and "name" in i)
        if len(items) < PER_PAGE:
            break
    return names


def existing_file_sha(
    github: GitHubClient, owner: str, repo: str, path: str, base: str
) -> str | None:
    """base 브랜치에 같은 파일이 있으면 blob sha, 없으면 None."""
    try:
        text = github.call(
            "get_file_contents",
            {"owner": owner, "repo": repo, "path": path, "ref": f"refs/heads/{base}"},
        )
    except GitHubToolError as exc:
        if FILE_MISSING_TEXT in str(exc):
            return None
        raise
    match = _BLOB_SHA.search(text)
    if not match:
        raise GitHubToolError(f"`{path}`가 파일이 아니거나 sha를 읽지 못했습니다.")
    return match.group(1)


def _failed(message: str) -> dict:
    log_event("review.prepare_failed", reason=message)
    return {"pr_status": "failed", "answer": mask(message)}


def make_review_prepare_node(github: GitHubClient | None = None):
    """review_prepare 노드. github을 비우면 처음 호출할 때 읽기 전용 MCP 클라이언트를 만든다."""
    holder: dict[str, GitHubClient] = {}
    if github is not None:
        holder["github"] = github

    def review_prepare_node(state: J2AState) -> dict:
        if "github" not in holder:
            holder["github"] = GitHubMCP(REVIEW_READ_TOOLS)
        gh = holder["github"]
        repo = state.get("repo") or ""
        owner, name_ = split_repo(repo)
        base = state.get("pr_base") or DEFAULT_BASE
        try:
            name = normalize_name(state.get("pr_name"))
            branch = branch_name(name, state["request_id"])
            path = workflow_path(name)
            branches = list_all_branches(gh, owner, name_)
            if base not in branches:
                return _failed(f"base 브랜치 `{base}`가 저장소 `{repo}`에 없습니다.")
            if branch in branches:
                return _failed(
                    f"브랜치 `{branch}`가 저장소 `{repo}`에 이미 있습니다. "
                    "다른 이름(--name)으로 다시 요청하세요."
                )
            sha = existing_file_sha(gh, owner, name_, path, base)
        except (InvalidName, GitHubToolError) as exc:
            return _failed(str(exc))
        target: PRTarget = {
            "base": base,
            "name": name,
            "branch": branch,
            "path": path,
            "existing_sha": sha,
        }
        log_event("review.prepared", branch=branch, path=path, overwrite=sha is not None)
        return {"pr_target": target, "pr_status": "waiting"}

    return review_prepare_node


def route_after_prepare(state: J2AState) -> str:
    return END if state.get("pr_status") == "failed" else "human_review"


# --- human_review: interrupt와 결정 -------------------------------------------------


def _again(notice: str) -> Command:
    """결정을 받아들이지 않고 안내와 함께 승인 화면으로 돌아간다."""
    log_event("review.notice", notice=notice)
    return Command(goto="human_review", update={"review_notice": notice})


def _decision(kind: str, reviewer: str, sha: str | None) -> ReviewDecision:
    return {
        "decision": kind,  # type: ignore[typeddict-item]
        "approved_yaml_sha256": sha,
        "reviewer": reviewer,
        "decided_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _edit(state: J2AState, view: dict[str, Any], raw: dict[str, Any]) -> Command:
    update: dict[str, Any] = {"review_notice": None}
    goto = "human_review"
    title, body = raw.get("title"), raw.get("body")
    if isinstance(title, str) and title.strip() and mask(title.strip()) != view["title"]:
        update["pr_title"] = mask(title.strip())
    if isinstance(body, str) and body.strip() and mask(body) != view["body"]:
        update["pr_body"] = mask(body)
    name = raw.get("name")
    target = state.get("pr_target")
    if isinstance(name, str) and name.strip():
        try:
            normalized = normalize_name(name)
        except InvalidName as exc:
            return _again(str(exc))
        if target is None or normalized != target["name"]:
            update["pr_name"] = normalized
            update["pr_target"] = None
            goto = "review_prepare"
    yml = raw.get("yaml")
    result = state.get("result")
    if isinstance(yml, str) and result is not None and mask(yml) != view["yaml"]:
        update["result"] = result.model_copy(update={"workflow_yaml": mask(yml)})
        goto = "review_validator"
    if len(update) == 1:
        return _again(NO_CHANGE_NOTICE)
    log_event(
        "review.decision", decision="edit", fields=sorted(k for k in update if k != "review_notice")
    )
    return Command(goto=goto, update=update)


def apply_decision(state: J2AState, view: dict[str, Any], raw: Any) -> Command:
    """사람의 결정을 코드로 검사해 다음 노드를 고른다."""
    if not isinstance(raw, dict) or raw.get("decision") not in DECISIONS:
        return _again("결정은 approve, edit, reject 중 하나여야 합니다.")
    reviewer = str(raw.get("reviewer") or "").strip()
    if not reviewer:
        return _again("결정자 이름이 필요합니다.")
    kind = raw["decision"]

    if kind == "reject":
        log_event("review.decision", decision="reject", reviewer=reviewer)
        return Command(
            goto=END,
            update={
                "review": _decision("reject", reviewer, None),
                "review_notice": None,
                "pr_status": "rejected",
                "answer": REJECTED_MESSAGE,
            },
        )
    if kind == "edit":
        return _edit(state, view, raw)

    if view["edit_errors"]:
        return _again("수정 검증을 통과하지 못한 yml은 승인할 수 없습니다. yml을 다시 고치세요.")
    if raw.get("yaml_sha256") != view["yaml_sha256"]:
        return _again("승인 화면의 yml과 지금 yml이 다릅니다. 다시 확인한 뒤 승인하세요.")
    if view["overwrite"] and raw.get("confirm_overwrite") is not True:
        return _again(
            f"`{view['path']}`에 기존 파일이 있습니다. 덮어쓰기를 확인해야 승인할 수 있습니다."
        )
    log_event(
        "review.decision",
        decision="approve",
        reviewer=reviewer,
        approved_yaml_sha256=view["yaml_sha256"],
    )
    return Command(
        goto="pr_publisher",
        update={
            "review": _decision("approve", reviewer, view["yaml_sha256"]),
            "review_notice": None,
        },
    )


def human_review_node(state: J2AState) -> Command:
    """승인 화면을 내보내고 멈춘다. 이어 갈 때 받은 결정으로 다음 노드를 고른다."""
    view = build_review_view(state)
    log_event("review.waiting", branch=view["branch"], overwrite=view["overwrite"])
    raw = interrupt(view)
    return apply_decision(state, view, raw)

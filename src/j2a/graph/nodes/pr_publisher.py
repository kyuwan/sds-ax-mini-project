"""PR Publisher 코드 노드 (SERVICE.md 3.2·4.4절).

Human Review에서 승인한 뒤에만 실행된다. 쓰기 tool 3개만 정해진 순서로 부른다.
  1. 승인 해시 비교: 커밋할 yml(마스킹한 최종본)의 sha256이 승인 때 기록한 해시와 다르면
     쓰기 없이 중단
  2. `create_branch` (base에서) → 3. `create_or_update_file` (기존 파일이면 sha 포함) →
  4. `create_pull_request` (본문은 변환 보고서)
merge·삭제 tool은 allowlist에 없어서 부를 수 없다. 중간에 실패하면 이미 만든 것을 알려 주고 끝낸다.
"""

import json
import re

from j2a.graph.nodes.human_review import (
    committed_yaml,
    pr_body,
    pr_title,
    split_repo,
    yaml_sha256,
)
from j2a.graph.state import J2AState
from j2a.logging_setup import log_event
from j2a.masking import mask
from j2a.tools.github_mcp import PUBLISH_TOOLS, GitHubClient, GitHubMCP, GitHubToolError

_PR_URL = re.compile(r"https://[^\s\"'<>]+/pull/\d+")

NOT_APPROVED = "승인 기록이 없어 PR을 만들지 않았습니다."
HASH_MISMATCH = "커밋할 yml이 승인한 yml과 다릅니다. GitHub에 아무것도 쓰지 않고 중단했습니다."


def _failed(message: str) -> dict:
    log_event("pr.failed", reason=message)
    return {"pr_status": "failed", "answer": mask(message)}


def pr_url_from(text: str) -> str | None:
    """`create_pull_request` 결과에서 PR 링크를 꺼낸다."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        for key in ("html_url", "url"):
            value = data.get(key)
            if isinstance(value, str) and _PR_URL.fullmatch(value):
                return value
    match = _PR_URL.search(text)
    return match.group(0) if match else None


def make_pr_publisher_node(github: GitHubClient | None = None):
    """PR Publisher 노드. github을 비우면 처음 호출할 때 PR 전용 MCP 클라이언트를 만든다."""
    holder: dict[str, GitHubClient] = {}
    if github is not None:
        holder["github"] = github

    def pr_publisher_node(state: J2AState) -> dict:
        review = state.get("review")
        target = state.get("pr_target")
        if not review or review.get("decision") != "approve" or target is None:
            return _failed(NOT_APPROVED)
        yml = committed_yaml(state)
        if yaml_sha256(yml) != review.get("approved_yaml_sha256"):
            return _failed(HASH_MISMATCH)

        if "github" not in holder:
            holder["github"] = GitHubMCP(PUBLISH_TOOLS)
        gh = holder["github"]
        owner, repo = split_repo(state.get("repo") or "")
        branch, base = target["branch"], target["base"]
        title = pr_title(state)
        done: list[str] = []
        try:
            gh.call(
                "create_branch",
                {"owner": owner, "repo": repo, "branch": branch, "from_branch": base},
            )
            done.append(f"브랜치 `{branch}`")
            file_args = {
                "owner": owner,
                "repo": repo,
                "path": target["path"],
                "content": yml,
                "message": title,
                "branch": branch,
            }
            if target.get("existing_sha"):
                file_args["sha"] = target["existing_sha"]
            gh.call("create_or_update_file", file_args)
            done.append(f"`{target['path']}` 커밋")
            out = gh.call(
                "create_pull_request",
                {
                    "owner": owner,
                    "repo": repo,
                    "title": title,
                    "body": pr_body(state),
                    "head": branch,
                    "base": base,
                },
            )
        except GitHubToolError as exc:
            left = f" 이미 만든 것: {', '.join(done)}. 필요하면 직접 정리하세요." if done else ""
            return _failed(f"PR 생성 중 실패했습니다. {exc}{left}")

        url = pr_url_from(out)
        log_event("pr.created", url=url, branch=branch)
        answer = f"PR을 만들었습니다: {url}" if url else "PR을 만들었지만 링크를 읽지 못했습니다."
        return {"pr_url": url, "pr_status": "created", "answer": answer}

    return pr_publisher_node

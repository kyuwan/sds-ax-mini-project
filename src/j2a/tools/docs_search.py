"""`search_github_docs`·`search_jenkins_docs` tool: 공식 문서 검색 (SERVICE.md 4.1절, 4.2절).

- Tavily `include_domains`로 검색 도메인을 제한하고, 결과 URL의 호스트를 코드로 다시 확인한다.
- 상위 몇 개 페이지는 httpx로 가져와 본문 텍스트를 뽑는다. 리다이렉트는 한 단계씩 따라가며
  매번 호스트를 확인한다. 가져오지 못하면 Tavily 요약을 쓴다.
- 쿼리는 Tavily로 보내기 전에, 결과는 LLM으로 돌려주기 전에 마스킹한다(SERVICE.md 7절).
  MaskingMiddleware는 AI 메시지의 tool 인자를 가리지 않으므로 tool 안에서 직접 마스킹한다.
- 오류가 나도 예외를 던지지 않고 안내 문자열을 돌려준다. QA는 가이드 답변을 이어 갈 수 있다.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

import httpx
from langchain_core.tools import BaseTool, tool

from j2a.config import load_settings
from j2a.logging_setup import log_event
from j2a.masking import mask

GITHUB_DOCS_DOMAIN = "docs.github.com"
JENKINS_DOCS_DOMAIN = "jenkins.io"
MAX_RESULTS = 5
FETCH_PAGES = 2  # 본문을 가져올 상위 결과 수
MAX_PAGE_CHARS = 4_000
MAX_SNIPPET_CHARS = 500
FETCH_TIMEOUT = 10.0
MAX_REDIRECTS = 3
NO_RESULT = "관련 공식 문서를 찾지 못했습니다."
SEARCH_FAILED = "공식 문서 검색에 실패했습니다({error}). 사내 가이드로 답하세요."

_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head"}


class SearchClient(Protocol):
    def search(self, query: str, **kwargs: Any) -> dict: ...


@dataclass(frozen=True)
class DocHit:
    title: str
    url: str
    text: str


def host_allowed(url: str, domain: str) -> bool:
    """https이고 호스트가 `domain`이거나 그 하위 도메인이면 참."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and (host == domain or host.endswith("." + domain))


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def html_to_text(html: str) -> str:
    """HTML에서 본문 텍스트만 뽑는다(script·style 등 제외). 공백은 하나로 줄인다."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return " ".join(" ".join(parser.parts).split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def fetch_page(url: str, domain: str, http: httpx.Client) -> str | None:
    """허용 도메인 안에서만 페이지를 가져와 본문 텍스트를 돌려준다. 실패하면 None."""
    for _ in range(MAX_REDIRECTS + 1):
        if not host_allowed(url, domain):
            log_event("docs.fetch_blocked", host=urlsplit(url).hostname)
            return None
        try:
            response = http.get(url, follow_redirects=False, timeout=FETCH_TIMEOUT)
        except httpx.HTTPError as exc:
            log_event("docs.fetch_error", error=type(exc).__name__)
            return None
        if response.is_redirect:
            url = urljoin(url, response.headers.get("location", ""))
            continue
        if response.status_code != 200:
            log_event("docs.fetch_error", status=response.status_code)
            return None
        if "html" not in response.headers.get("content-type", "html"):
            return None
        return html_to_text(response.text) or None
    log_event("docs.fetch_error", error="too_many_redirects")
    return None


def search_docs(query: str, domain: str, client: SearchClient, http: httpx.Client) -> list[DocHit]:
    """마스킹한 쿼리로 `domain`만 검색하고, 상위 페이지 본문을 가져온다."""
    response = client.search(mask(query), include_domains=[domain], max_results=MAX_RESULTS)
    hits: list[DocHit] = []
    for item in response.get("results") or []:
        url = str(item.get("url") or "")
        if not host_allowed(url, domain):
            continue
        snippet = str(item.get("content") or "")
        text = fetch_page(url, domain, http) if len(hits) < FETCH_PAGES else None
        body = _clip(text, MAX_PAGE_CHARS) if text else _clip(snippet, MAX_SNIPPET_CHARS)
        hits.append(DocHit(title=str(item.get("title") or url), url=url, text=body))
    return hits


def format_docs(hits: list[DocHit]) -> str:
    """검색 결과를 `[n] 제목 | URL` + 본문으로 만든다. 마스킹을 거친다."""
    if not hits:
        return NO_RESULT
    blocks = [f"[{n}] {h.title} | {h.url}\n{h.text}" for n, h in enumerate(hits, 1)]
    return mask("\n\n".join(blocks))


def _default_client() -> SearchClient:
    from tavily import TavilyClient

    settings = load_settings()
    settings.require("tavily")
    return TavilyClient(api_key=settings.tavily_api_key)


def make_docs_search_tools(
    client: SearchClient | None = None,
    http: httpx.Client | None = None,
    client_factory: Callable[[], SearchClient] = _default_client,
) -> list[BaseTool]:
    """`search_github_docs`, `search_jenkins_docs` tool을 만든다.

    client가 없으면 처음 호출할 때 Tavily 클라이언트를 만든다(`TAVILY_API_KEY` 필요).
    """
    state: dict[str, Any] = {}
    lock = threading.Lock()
    if client is not None:
        state["client"] = client
    if http is not None:
        state["http"] = http

    def run(query: str, domain: str) -> str:
        try:
            with lock:
                if "client" not in state:
                    state["client"] = client_factory()
                if "http" not in state:
                    state["http"] = httpx.Client()
            hits = search_docs(query, domain, state["client"], state["http"])
        except Exception as exc:  # tool 오류로 QA 전체가 멈추지 않게 한다
            log_event("docs.search_error", domain=domain, error=type(exc).__name__)
            return SEARCH_FAILED.format(error=type(exc).__name__)
        log_event("docs.search", domain=domain, hits=len(hits))
        return format_docs(hits)

    @tool
    def search_github_docs(query: str) -> str:
        """GitHub 공식 문서(docs.github.com)만 검색한다. GitHub Actions 문법, 워크플로, secret 등.

        결과마다 `[n] 제목 | URL`과 본문 일부가 나온다. 인용할 때는 URL을 쓴다.
        사내 가이드에 없는 내용을 보충할 때만 쓴다.
        """
        return run(query, GITHUB_DOCS_DOMAIN)

    @tool
    def search_jenkins_docs(query: str) -> str:
        """Jenkins 공식 문서(jenkins.io)만 검색한다. Jenkinsfile 문법, 파이프라인 step, 플러그인 등.

        결과마다 `[n] 제목 | URL`과 본문 일부가 나온다. 인용할 때는 URL을 쓴다.
        사내 가이드에 없는 내용을 보충할 때만 쓴다.
        """
        return run(query, JENKINS_DOCS_DOMAIN)

    return [search_github_docs, search_jenkins_docs]

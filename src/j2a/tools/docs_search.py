"""`search_github_docs` tool: GitHub 공식 문서 검색 (SERVICE.md 4.1절, 4.2절).

- docs.github.com 공식 검색 API(`/api/search/v1`)로 찾는다. API 키가 필요 없다.
- 결과 URL의 호스트를 코드로 다시 확인해, docs.github.com 밖의 결과는 버린다.
- 상위 몇 개 페이지는 httpx로 가져와 본문 텍스트를 뽑는다. 리다이렉트는 한 단계씩 따라가며
  매번 호스트를 확인한다. 가져오지 못하면 검색 결과의 요약을 쓴다.
- 쿼리는 API로 보내기 전에, 결과는 LLM으로 돌려주기 전에 마스킹한다(SERVICE.md 7절).
  MaskingMiddleware는 AI 메시지의 tool 인자를 가리지 않으므로 tool 안에서 직접 마스킹한다.
- 오류가 나도 예외를 던지지 않고 안내 문자열을 돌려준다. QA는 가이드 답변을 이어 갈 수 있다.
"""

import threading
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from langchain_core.tools import BaseTool, tool

from j2a.logging_setup import log_event
from j2a.masking import mask

GITHUB_DOCS_DOMAIN = "docs.github.com"
GITHUB_SEARCH_URL = "https://docs.github.com/api/search/v1"
GITHUB_SEARCH_PARAMS = {"version": "free-pro-team@latest", "language": "en"}
MAX_RESULTS = 5
FETCH_PAGES = 2  # 본문을 가져올 상위 결과 수
MAX_PAGE_CHARS = 4_000
MAX_SNIPPET_CHARS = 500
HTTP_TIMEOUT = 10.0
MAX_REDIRECTS = 3
NO_RESULT = "관련 공식 문서를 찾지 못했습니다."
SEARCH_FAILED = "공식 문서 검색에 실패했습니다({error}). 사내 가이드로 답하세요."

_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head", "nav"}
_MAIN_TAGS = {"main", "article"}


@dataclass(frozen=True)
class SearchItem:
    title: str
    url: str
    snippet: str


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
        self.main_parts: list[str] = []
        self._skip = 0
        self._main = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _MAIN_TAGS:
            self._main += 1

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
        elif tag in _MAIN_TAGS and self._main:
            self._main -= 1

    def handle_data(self, data):
        if self._skip or not data.strip():
            return
        self.parts.append(data.strip())
        if self._main:
            self.main_parts.append(data.strip())


def html_to_text(html: str) -> str:
    """HTML에서 본문 텍스트만 뽑는다.

    `<main>`이나 `<article>`이 있으면 그 안만 쓴다(메뉴 등 제외). script·style 등은 뺀다.
    공백은 하나로 줄인다.
    """
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    parts = parser.main_parts or parser.parts
    return " ".join(" ".join(parts).split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def search_github(query: str, http: httpx.Client) -> list[SearchItem]:
    """docs.github.com 공식 검색 API로 찾는다. `url`은 상대 경로라 호스트를 붙인다."""
    response = http.get(
        GITHUB_SEARCH_URL,
        params={**GITHUB_SEARCH_PARAMS, "query": mask(query), "size": MAX_RESULTS},
        timeout=HTTP_TIMEOUT,
    )
    response.raise_for_status()
    items = []
    for hit in response.json().get("hits") or []:
        highlights = hit.get("highlights") or {}
        # 하이라이트에 `<mark>` 태그가 섞여 오므로 텍스트만 남긴다
        snippet = html_to_text(" ".join(highlights.get("content_explicit") or []))
        url = urljoin(f"https://{GITHUB_DOCS_DOMAIN}", str(hit.get("url") or ""))
        items.append(SearchItem(str(hit.get("title") or url), url, snippet))
    return items


def fetch_page(url: str, domain: str, http: httpx.Client) -> str | None:
    """허용 도메인 안에서만 페이지를 가져와 본문 텍스트를 돌려준다. 실패하면 None."""
    for _ in range(MAX_REDIRECTS + 1):
        if not host_allowed(url, domain):
            log_event("docs.fetch_blocked", host=urlsplit(url).hostname)
            return None
        try:
            response = http.get(url, follow_redirects=False, timeout=HTTP_TIMEOUT)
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


def collect_hits(items: list[SearchItem], domain: str, http: httpx.Client) -> list[DocHit]:
    """허용 도메인 결과만 남기고, 상위 페이지는 본문을, 나머지는 요약을 쓴다."""
    hits: list[DocHit] = []
    for item in items:
        if not host_allowed(item.url, domain):
            continue
        text = fetch_page(item.url, domain, http) if len(hits) < FETCH_PAGES else None
        body = _clip(text, MAX_PAGE_CHARS) if text else _clip(item.snippet or "", MAX_SNIPPET_CHARS)
        hits.append(DocHit(title=item.title, url=item.url, text=body))
    return hits


def format_docs(hits: list[DocHit]) -> str:
    """검색 결과를 `[n] 제목 | URL` + 본문으로 만든다. 마스킹을 거친다."""
    if not hits:
        return NO_RESULT
    blocks = [f"[{n}] {h.title} | {h.url}\n{h.text}" for n, h in enumerate(hits, 1)]
    return mask("\n\n".join(blocks))


def make_docs_search_tool(http: httpx.Client | None = None) -> BaseTool:
    """`search_github_docs` tool을 만든다. http를 비우면 처음 호출할 때 만든다."""
    state: dict[str, Any] = {}
    lock = threading.Lock()
    if http is not None:
        state["http"] = http

    @tool
    def search_github_docs(query: str) -> str:
        """GitHub 공식 문서(docs.github.com)만 검색한다. GitHub Actions 문법, 워크플로, secret 등.

        영어 쿼리가 잘 찾는다. 결과마다 `[n] 제목 | URL`과 본문 일부가 나온다.
        인용할 때는 URL을 쓴다. 사내 가이드에 없는 내용을 보충할 때만 쓴다.
        """
        try:
            with lock:
                if "http" not in state:
                    state["http"] = httpx.Client()
            client = state["http"]
            hits = collect_hits(search_github(query, client), GITHUB_DOCS_DOMAIN, client)
        except Exception as exc:  # tool 오류로 QA 전체가 멈추지 않게 한다
            log_event("docs.search_error", error=type(exc).__name__)
            return SEARCH_FAILED.format(error=type(exc).__name__)
        log_event("docs.search", hits=len(hits))
        return format_docs(hits)

    return search_github_docs

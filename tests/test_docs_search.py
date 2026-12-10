"""tools/docs_search.py 테스트 (T25). httpx.MockTransport를 쓴다(네트워크 없음)."""

import httpx
import pytest

from j2a.tools.docs_search import (
    GITHUB_DOCS_DOMAIN,
    GITHUB_SEARCH_URL,
    MAX_PAGE_CHARS,
    MAX_RESULTS,
    NO_RESULT,
    fetch_page,
    host_allowed,
    html_to_text,
    make_docs_search_tool,
)

FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5
GH_PATH = "/en/actions/security-guides/using-secrets"
GH = f"https://docs.github.com{GH_PATH}"


def page(body: str) -> str:
    return f"<html><head><title>t</title><style>.x{{}}</style></head><body>{body}</body></html>"


def html_response(body: str) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/html"}, text=page(body))


def gh_hit(path: str, title: str, snippet: str = "") -> dict:
    """docs.github.com 검색 API의 hit 형식. `url`은 상대 경로이고 하이라이트에 `<mark>`가 섞인다."""
    return {
        "id": path,
        "url": path,
        "title": title,
        "breadcrumbs": "Actions",
        "highlights": {
            "content": [f"<mark>{snippet}</mark>"],
            "content_explicit": [f"<mark>{snippet}</mark>"],
        },
    }


def mock_http(pages: dict[str, httpx.Response], hits: list[dict] | None = None):
    """GitHub 검색 API와 문서 페이지를 흉내 내는 httpx 클라이언트."""
    requested: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request)
        if str(request.url).startswith(GITHUB_SEARCH_URL):
            return httpx.Response(200, json={"meta": {}, "hits": hits or []})
        return pages.get(str(request.url), httpx.Response(404))

    return httpx.Client(transport=httpx.MockTransport(handler)), requested


def search(http, query: str = "q") -> str:
    return make_docs_search_tool(http=http).invoke({"query": query})


def page_urls(requested) -> list[str]:
    return [str(r.url) for r in requested if not str(r.url).startswith(GITHUB_SEARCH_URL)]


def test_tool_name():
    assert make_docs_search_tool(http=mock_http({})[0]).name == "search_github_docs"


def test_query_is_masked_and_sent_to_official_api():
    http, requested = mock_http({})

    search(http, f"TOKEN={FAKE_TOKEN} secrets")

    (request,) = requested
    assert str(request.url).startswith(GITHUB_SEARCH_URL)
    params = request.url.params
    assert FAKE_TOKEN not in params["query"]
    assert "***" in params["query"]
    assert params["version"] == "free-pro-team@latest"
    assert params["language"] == "en"
    assert params["size"] == str(MAX_RESULTS)


def test_relative_urls_are_fetched_and_formatted():
    hits = [
        gh_hit(GH_PATH, "Using secrets", "요약1"),
        gh_hit("/en/actions/contexts", "Contexts", "s2"),
        gh_hit("/en/third", "Third", "세번째 요약"),
    ]
    http, requested = mock_http(
        {
            GH: html_response("<h1>Secrets</h1><script>evil()</script><p>Use secrets.</p>"),
            "https://docs.github.com/en/actions/contexts": html_response("<p>Contexts body</p>"),
        },
        hits,
    )

    out = search(http)

    assert f"[1] Using secrets | {GH}" in out
    assert "Secrets Use secrets." in out
    assert "evil" not in out
    assert "Contexts body" in out
    assert "세번째 요약" in out  # 세 번째부터는 가져오지 않고 요약을 쓴다
    assert "<mark>" not in out
    assert len(page_urls(requested)) == 2


def test_results_outside_domain_are_dropped():
    hits = [
        gh_hit("https://evil.example.com/x", "악성", "x"),
        gh_hit("http://docs.github.com/en", "http", "x"),
        gh_hit(GH_PATH, "좋음", "요약"),
    ]
    http, requested = mock_http({GH: html_response("<p>본문</p>")}, hits)

    out = search(http)

    assert "악성" not in out and "[1] 좋음" in out
    assert page_urls(requested) == [GH]


def test_redirect_outside_domain_is_not_followed():
    http, requested = mock_http(
        {GH: httpx.Response(302, headers={"location": "https://evil.example.com/x"})},
        [gh_hit(GH_PATH, "리다이렉트", "요약 대신")],
    )

    out = search(http)

    assert page_urls(requested) == [GH]
    assert "요약 대신" in out


def test_redirect_inside_domain_is_followed():
    target = "https://docs.github.com/en/actions/how-tos/use-secrets"
    http, requested = mock_http(
        {
            GH: httpx.Response(301, headers={"location": "/en/actions/how-tos/use-secrets"}),
            target: html_response("<p>Moved</p>"),
        }
    )

    assert fetch_page(GH, GITHUB_DOCS_DOMAIN, http) == "Moved"
    assert str(requested[-1].url) == target


def test_page_text_is_truncated_and_masked():
    body = f"<p>token {FAKE_TOKEN}</p><p>{'가' * (MAX_PAGE_CHARS * 2)}</p>"
    http, _ = mock_http({GH: html_response(body)}, [gh_hit(GH_PATH, "긴 문서")])

    out = search(http)

    assert FAKE_TOKEN not in out
    assert out.count("가") < MAX_PAGE_CHARS
    assert out.endswith("…")


def test_no_results():
    assert search(mock_http({})[0]) == NO_RESULT


def test_api_error_returns_message():
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))

    out = search(http)

    assert "실패" in out and "HTTPStatusError" in out


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("https://docs.github.com/en", True),
        ("https://github.com/en", False),
        ("https://docs.github.com.evil.io/", False),
        ("http://docs.github.com/en", False),
    ],
)
def test_host_allowed(url, ok):
    assert host_allowed(url, GITHUB_DOCS_DOMAIN) is ok


def test_html_to_text_skips_script_and_style():
    assert html_to_text(page("<p>a</p><script>b()</script><p> c </p>")) == "a c"


def test_html_to_text_prefers_main():
    html = page("<nav>메뉴</nav><header>머리</header><main><p>본문</p></main><footer>꼬리</footer>")

    assert html_to_text(html) == "본문"

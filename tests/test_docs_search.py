"""tools/docs_search.py 테스트 (T25). 가짜 Tavily와 httpx.MockTransport를 쓴다(네트워크 없음)."""

import httpx
import pytest

from j2a.tools.docs_search import (
    GITHUB_DOCS_DOMAIN,
    JENKINS_DOCS_DOMAIN,
    MAX_PAGE_CHARS,
    MAX_RESULTS,
    NO_RESULT,
    fetch_page,
    host_allowed,
    html_to_text,
    make_docs_search_tools,
)

FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5
GH = "https://docs.github.com/en/actions/security-guides/using-secrets"


class FakeTavily:
    def __init__(self, results=None, error=None):
        self.results = results or []
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def search(self, query, **kwargs):
        self.calls.append((query, kwargs))
        if self.error:
            raise self.error
        return {"results": self.results}


def page(body: str) -> str:
    return f"<html><head><title>t</title><style>.x{{}}</style></head><body>{body}</body></html>"


def mock_http(pages: dict[str, httpx.Response]) -> tuple[httpx.Client, list[str]]:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        return pages.get(url, httpx.Response(404))

    return httpx.Client(transport=httpx.MockTransport(handler)), requested


def html_response(body: str) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/html"}, text=page(body))


def tools_by_name(client, http):
    return {t.name: t for t in make_docs_search_tools(client=client, http=http)}


def test_query_is_masked_and_domain_restricted():
    tavily = FakeTavily()
    http, _ = mock_http({})
    tools = tools_by_name(tavily, http)

    tools["search_github_docs"].invoke({"query": f"GITHUB_TOKEN={FAKE_TOKEN} secret 등록"})
    tools["search_jenkins_docs"].invoke({"query": "withCredentials"})

    (gh_query, gh_kwargs), (jk_query, jk_kwargs) = tavily.calls
    assert FAKE_TOKEN not in gh_query
    assert "***" in gh_query
    assert gh_kwargs["include_domains"] == [GITHUB_DOCS_DOMAIN]
    assert gh_kwargs["max_results"] == MAX_RESULTS
    assert jk_query == "withCredentials"
    assert jk_kwargs["include_domains"] == [JENKINS_DOCS_DOMAIN]


def test_fetches_top_pages_and_formats_with_url():
    results = [
        {"title": "Using secrets", "url": GH, "content": "요약1"},
        {
            "title": "Contexts",
            "url": "https://docs.github.com/en/actions/contexts",
            "content": "s2",
        },
        {"title": "Third", "url": "https://docs.github.com/en/third", "content": "세번째 요약"},
    ]
    http, requested = mock_http(
        {
            GH: html_response("<h1>Secrets</h1><script>evil()</script><p>Use secrets.</p>"),
            "https://docs.github.com/en/actions/contexts": html_response("<p>Contexts body</p>"),
        }
    )

    out = tools_by_name(FakeTavily(results), http)["search_github_docs"].invoke({"query": "q"})

    assert f"[1] Using secrets | {GH}" in out
    assert "Secrets Use secrets." in out
    assert "evil" not in out
    assert "Contexts body" in out
    assert "세번째 요약" in out  # 세 번째부터는 가져오지 않고 요약을 쓴다
    assert len(requested) == 2


def test_results_outside_domain_are_dropped():
    results = [
        {"title": "악성", "url": "https://evil.example.com/docs.github.com", "content": "x"},
        {"title": "http", "url": "http://docs.github.com/en", "content": "x"},
        {"title": "좋음", "url": GH, "content": "요약"},
    ]
    http, requested = mock_http({GH: html_response("<p>본문</p>")})

    out = tools_by_name(FakeTavily(results), http)["search_github_docs"].invoke({"query": "q"})

    assert "악성" not in out and "[1] 좋음" in out
    assert requested == [GH]


def test_redirect_outside_domain_is_not_followed():
    results = [{"title": "리다이렉트", "url": GH, "content": "요약 대신"}]
    http, requested = mock_http(
        {GH: httpx.Response(302, headers={"location": "https://evil.example.com/x"})}
    )

    out = tools_by_name(FakeTavily(results), http)["search_github_docs"].invoke({"query": "q"})

    assert requested == [GH]
    assert "요약 대신" in out


def test_redirect_inside_domain_is_followed():
    target = "https://www.jenkins.io/doc/book/pipeline/"
    http, requested = mock_http(
        {
            "https://jenkins.io/doc/book/pipeline/": httpx.Response(
                301, headers={"location": target}
            ),
            target: html_response("<p>Pipeline</p>"),
        }
    )

    text = fetch_page("https://jenkins.io/doc/book/pipeline/", JENKINS_DOCS_DOMAIN, http)

    assert text == "Pipeline"
    assert requested[-1] == target


def test_page_text_is_truncated_and_masked():
    results = [{"title": "긴 문서", "url": GH, "content": ""}]
    body = f"<p>token {FAKE_TOKEN}</p><p>{'가' * (MAX_PAGE_CHARS * 2)}</p>"
    http, _ = mock_http({GH: html_response(body)})

    out = tools_by_name(FakeTavily(results), http)["search_github_docs"].invoke({"query": "q"})

    assert FAKE_TOKEN not in out
    assert out.count("가") < MAX_PAGE_CHARS
    assert out.endswith("…")


def test_no_results():
    http, _ = mock_http({})

    out = tools_by_name(FakeTavily(), http)["search_jenkins_docs"].invoke({"query": "q"})

    assert out == NO_RESULT


def test_search_error_returns_message():
    http, _ = mock_http({})
    tavily = FakeTavily(error=RuntimeError("down"))

    out = tools_by_name(tavily, http)["search_github_docs"].invoke({"query": "q"})

    assert "실패" in out and "RuntimeError" in out


def test_client_is_created_lazily():
    made = []

    def factory():
        made.append(1)
        return FakeTavily()

    http, _ = mock_http({})
    tools = make_docs_search_tools(http=http, client_factory=factory)
    assert made == []

    tools[0].invoke({"query": "q"})
    tools[1].invoke({"query": "q"})
    assert made == [1]


@pytest.mark.parametrize(
    ("url", "domain", "ok"),
    [
        ("https://docs.github.com/en", GITHUB_DOCS_DOMAIN, True),
        ("https://github.com/en", GITHUB_DOCS_DOMAIN, False),
        ("https://docs.github.com.evil.io/", GITHUB_DOCS_DOMAIN, False),
        ("https://www.jenkins.io/doc", JENKINS_DOCS_DOMAIN, True),
        ("https://jenkins.io/doc", JENKINS_DOCS_DOMAIN, True),
        ("https://notjenkins.io/doc", JENKINS_DOCS_DOMAIN, False),
        ("http://www.jenkins.io/doc", JENKINS_DOCS_DOMAIN, False),
    ],
)
def test_host_allowed(url, domain, ok):
    assert host_allowed(url, domain) is ok


def test_html_to_text_skips_script_and_style():
    assert html_to_text(page("<p>a</p><script>b()</script><p> c </p>")) == "a c"

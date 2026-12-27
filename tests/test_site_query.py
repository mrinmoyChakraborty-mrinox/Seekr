import asyncio
from urllib.parse import parse_qs, urlsplit

from app.access import Access, Page
from app.discovery import site_search

URL = "https://demo-abc.sites.hack.produck.dev/search"
HIT = b'{"results":[{"url":"/guide","title":"Guide"}]}'


def run(monkeypatch, empty):
    calls = []

    async def get(self, raw, **kwargs):
        calls.append(raw)
        asked = urlsplit(raw).query
        return Page(raw, HIT if asked else empty, "text/html")

    monkeypatch.setattr(Access, "get", get)
    return asyncio.run(site_search(URL, query="job queue test")), calls


def test_json_endpoint_gets_q(monkeypatch):
    rows, calls = run(monkeypatch, b'{"results":[]}')
    assert rows and parse_qs(urlsplit(calls[1]).query) == {"q": ["job queue test"]}


def test_form_field_name_is_used(monkeypatch):
    rows, calls = run(
        monkeypatch, b'<form action="/search"><input type="search" name="term"></form>'
    )
    assert rows and "term=job+queue+test" in calls[1]


def test_no_cross_origin_form(monkeypatch):
    rows, calls = run(
        monkeypatch,
        b'<form action="https://other.test/search"><input type="search" name="term"></form>',
    )
    assert not rows and calls == [URL]


def test_unrelated_form_is_not_submitted(monkeypatch):
    _, calls = run(
        monkeypatch,
        b'<form action="/subscribe"><input type="text" name="email"></form>',
    )
    assert calls == [URL, URL + "?q=job+queue+test"]


def test_do_not_repeat_existing_query():
    from app.discovery import query_url

    page = Page(URL + "?query=already", b"[]", "application/json")
    assert query_url(page, "second") is None


def test_results_on_other_test_sites_are_kept():
    from app.discovery import site_rows

    body = (
        b'{"results":[{"url":"https://other-abc.sites.hack.produck.dev/a","title":"A"},'
        b'{"url":"https://example.org/b","title":"B"},'
        b'{"url":"http://other-abc.sites.hack.produck.dev/c"},'
        b'{"url":"https://other-abc.sites.hack.produck.dev:8443/d"},'
        b'{"url":"https://other-abc.sites.hack.produck.dev.example.org/e"}]}'
    )
    assert [r["url"] for r in site_rows(body, URL)] == [
        "https://other-abc.sites.hack.produck.dev/a"
    ]


def test_other_site_handoff_is_anonymous(monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.test_backend import mock_http

    dest = "https://other-abc.sites.hack.produck.dev/guide"
    account = dict(
        username="test", password="fixture", cookie="sid=fixture", login_url=URL
    )
    base = dict(contract="agent-search/1", account=account)
    seen = []

    def handle(req):
        seen.append((req.method, req.headers.get("cookie")))
        if req.url.path == "/search":
            return httpx.Response(
                200, json={"results": [{"url": dest, "title": "Guide"}]}
            )
        return httpx.Response(200, html="<p>Guide evidence</p>")

    mock_http(monkeypatch, handle)
    with TestClient(app) as c:
        found = c.post(
            "/find",
            json=dict(
                base,
                query="guide",
                role=None,
                freshness=None,
                source={"search_url": URL},
            ),
        ).json()
        assert found["results"][0]["url"] == dest
        inspected = c.post("/inspect", json=dict(base, url=dest, query="guide")).json()
        opened = c.post(
            "/open",
            json=dict(base, url=dest, slice_id=inspected["outline"][0]["slice_id"]),
        ).json()
        assert opened["content"] == "Guide evidence"
    assert seen == [("GET", "sid=fixture"), ("GET", None), ("GET", None)]

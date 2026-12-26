import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
from playwright import async_api
from app.access import Access, Page
from app.outline import build, parse_page
from app.render import render
from app.schemas import InspectRequest
from tests.test_backend import mock_http

URL = "https://example.org/"
REQ = InspectRequest(contract="agent-search/1", url=URL, query="")


def test_identity(monkeypatch):
    sent = []

    def handler(req):
        sent.append(req.headers["user-agent"])
        return httpx.Response(403)

    mock_http(monkeypatch, handler)
    access = Access(URL, None)
    assert asyncio.run(access.get(URL)).status == 403
    assert len(sent) == 1 and "ContextLens" in sent[0]
    manager = MagicMock()
    browser = AsyncMock()
    manager.__aenter__.return_value.chromium.launch = AsyncMock(return_value=browser)
    monkeypatch.setattr(async_api, "async_playwright", lambda: manager)
    asyncio.run(render(Page(URL, b"<html></html>", "text/html"), access))
    assert browser.new_context.await_args.kwargs["user_agent"] == sent[0]


def test_plain_sections():
    raw = b"Index\n    10.2.3.  Retry-After\n\n10.2.3.  Retry-After\n   A server can indicate how long to wait.\n\n10.2.4.  Other\n   More."
    snap = parse_page(Page(URL, raw, "text/plain"), REQ)
    top = snap.preview("retry-after header").outline[0]
    assert top.title == "10.2.3. Retry-After"
    piece = snap.lookup(top.slice_id)
    assert "how long" in " ".join(map(str, snap.events[piece.start : piece.stop]))


def test_plain_preview():
    snap = parse_page(
        Page(
            URL,
            b"Brief introduction\n" + b"x" * 3000 + b"\nNext topic\n" + b"y" * 3000,
            "text/plain",
        ),
        REQ,
    )
    titles = [x.title for x in snap.preview("").outline]
    assert titles[0] == "Brief introduction" and all(
        t != "Overview" and len(t) <= 100 for t in titles
    )


def test_exact_phrase():
    snap = build(
        "<h1>Notes</h1><p>Requests: too many errors, code 429</p><h1>Codes</h1><p>429 Too Many Requests means rate limited</p>",
        REQ,
        URL,
    )
    assert snap.preview("429 too many requests").outline[0].title == "Codes"


def test_rare_words():
    snap = build(
        "<h2>Workers paid plan</h2>monthly usage" * 12
        + "<h2>Pricing</h2>Workers paid plan minimum charge is five dollars per month",
        REQ,
        URL,
    )
    assert (
        snap.preview("Workers paid plan minimum monthly charge").outline[0].title
        == "Pricing"
    )

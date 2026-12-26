import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.access import Access, Page
from app.main import app
from app.render import render as real_render
from app.schemas import InspectRequest

HTML = Path(__file__).with_name("fixtures").joinpath("js_listing.html").read_bytes()
REQ = InspectRequest(
    contract="agent-search/1", url="https://example.org/list/", query="lighthouse"
)


@pytest.fixture
def listing(monkeypatch):
    monkeypatch.setattr(
        Access, "get", AsyncMock(return_value=Page(REQ.url, HTML, "text/html"))
    )


def inspect():
    with TestClient(app) as client:
        return client.post("/inspect", json=REQ.model_dump(exclude_none=True)).json()


def test_thin_listing_renders(listing, monkeypatch):
    rendered = "<h1>Quotes to Scrape</h1><p>" + "A lighthouse on a hill. " * 10 + "</p>"
    render = AsyncMock(return_value=rendered)
    monkeypatch.setattr("app.outline.render", render)
    reply = inspect()
    print(reply)
    render.assert_awaited_once()
    assert reply["outline"][0]["tokens"] > 50 and not reply["warnings"]


@pytest.mark.parametrize(
    "result",
    [
        RuntimeError("launch failed"),
        HTML.decode(),
        "<h1>Quotes to Scrape</h1><p>One short quote survives.</p>",
        "<body></body>",
    ],
)
def test_incomplete_render_keeps_evidence(listing, monkeypatch, result):
    render = (
        AsyncMock(side_effect=result)
        if isinstance(result, Exception)
        else AsyncMock(return_value=result)
    )
    monkeypatch.setattr("app.outline.render", render)
    reply = inspect()
    assert reply["outline"][0]["title"] == "Quotes to Scrape"
    assert [w["code"] for w in reply["warnings"]] == ["partial"]
    if isinstance(result, str) and "survives" in result:
        assert reply["outline"][0]["tokens"] > 6
    render.assert_awaited_once()


@pytest.mark.skipif(
    os.getenv("RUN_CHROMIUM") != "1", reason="opt in to real sandboxed Chromium"
)
def test_real_listing(listing, monkeypatch):
    rendered = []

    async def capture(page, access):
        try:
            html = await real_render(page, access)
        except Exception as exc:
            print(type(exc).__name__, str(exc).splitlines()[0])
            raise
        rendered.append(html)
        return html

    monkeypatch.setattr("app.outline.render", capture)
    reply = inspect()
    print(reply)
    assert not reply["warnings"]
    assert reply["outline"][0]["tokens"] > 50
    from bs4 import BeautifulSoup

    quotes = BeautifulSoup(rendered[0], "html.parser").select(".quote")
    assert len(quotes) == 3 and "lighthouse" in quotes[0].get_text()


@pytest.mark.parametrize(
    "body",
    [
        b'<script type="application/ld+json">{"name":"example"}</script><h1>Short</h1>',
        b"<h1>Report</h1><p>"
        + b"Readable text. " * 20
        + b'</p><script src="/app.js"></script>',
    ],
)
def test_static_content_stays_static(monkeypatch, body):
    monkeypatch.setattr(
        Access, "get", AsyncMock(return_value=Page(REQ.url, body, "text/html"))
    )
    render = AsyncMock()
    monkeypatch.setattr("app.outline.render", render)
    assert not inspect()["warnings"]
    render.assert_not_awaited()

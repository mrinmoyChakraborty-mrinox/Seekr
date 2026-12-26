from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.access import Access, Page
from app.main import app
from app.outline import build
from app.schemas import InspectRequest

URL = "https://example.org/policy"
BASE = {"contract": "agent-search/1", "url": URL}
META = '<meta property="article:published_time" content="2024-02-29T23:30:00-08:00">'


@pytest.mark.parametrize(
    ("head", "body", "expected"),
    [
        (META, "", "2024-02-29"),
        (
            '<script type="application/ld+json">'
            '{"@graph":[{"@id":"#article","datePublished":"2025-03-06",'
            '"dateModified":"2025-04-01"}]}</script>',
            "",
            "2025-03-06",
        ),
        ("", "<p>Publication date: 7 June 2025</p>", "2025-06-07"),
        (
            "",
            '<p><span>Published</span> <time datetime="2025-06-07">June 7</time></p>',
            "2025-06-07",
        ),
        ("", '<time itemprop="datePublished" datetime="2025-06-07"></time>', "2025-06-07"),
        (
            META,
            '<p>Updated: <time datetime="2025-01-01">January 1</time></p>'
            "<p>Effective date: February 1, 2025</p>",
            "2024-02-29",
        ),
        (
            '<meta property="article:modified_time" content="2025-03-06">'
            '<script type="application/ld+json">{"dateModified":"2025-03-06"}</script>',
            '<p>Effective: <time datetime="2025-06-07">June 7</time></p>'
            '<time datetime="2025-06-08">June 8</time>',
            None,
        ),
        ("", "", None),
        (META, "<p>Published: 2025-06-07</p>", None),
        (META, "<p>Published: February 29, 2024</p>", "2024-02-29"),
        (
            '<meta property="article:published_time" content="2025-02-29">'
            '<script type="application/ld+json">{"datePublished":</script>',
            "<p>Published: 03/04/2025</p>",
            None,
        ),
        (
            '<script type="application/ld+json">'
            '{"datePublished":"2025-03-06","url":"https://example.org/other"}</script>',
            "",
            None,
        ),
    ],
)
def test_publication_date(head, body, expected):
    html = f"<html><head>{head}</head><body><main><p>Terms apply.</p>{body}</main></body></html>"
    request = InspectRequest(**BASE, query="")
    snapshot = build(html, request, URL)
    assert snapshot.published_on == expected
    assert set(snapshot.preview("").model_dump()) == {"outline", "warnings"}


def test_open_returns_date_without_changing_slice_id(monkeypatch):
    before = b"<html><head></head><body><p>Terms apply.</p></body></html>"
    after = before.replace(b"</head>", META.encode() + b"</head>")
    monkeypatch.setattr(
        Access, "get", AsyncMock(side_effect=[
            Page(URL, before, "text/html"),
            Page(URL, after, "text/html"),
        ]),
    )
    with TestClient(app) as client:
        outline = client.post("/inspect", json={**BASE, "query": ""}).json()
        slice_id = outline["outline"][0]["slice_id"]
        result = client.post("/open", json={**BASE, "slice_id": slice_id}).json()
        assert result == {
            "slice_id": slice_id,
            "kind": "section",
            "content": "Terms apply.",
            "date": "2024-02-29",
            "warnings": [],
        }


@pytest.mark.parametrize("attr", ["hidden", 'aria-hidden="true"', 'style="display: none !important"'])
def test_hidden_body_dates_do_not_override_structured_publisher_metadata(attr):
    from bs4 import BeautifulSoup

    from app.publication import publication_date

    body = (
        f'<main><div {attr}><p>Published: 2021-01-01</p>'
        '<time itemprop="datePublished" datetime="2022-02-02"></time></div>'
        f'<p><span {attr}>Published:</span> <time datetime="2023-03-03"></time></p>'
        f'<p>Published: <span {attr}>2020-01-01</span></p></main>'
    )
    soup = BeautifulSoup(body, "html.parser")
    assert publication_date(soup, URL) is None
    structured = '<script type="application/ld+json">{"datePublished":"2025-04-05"}</script>'
    soup = BeautifulSoup(f"<html><head>{structured}</head><body>{body}</body></html>", "html.parser")
    assert publication_date(soup, URL) == "2025-04-05"

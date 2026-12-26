"""Offline /inspect regressions. Run with -s to see context and latency measurements."""

import re
from time import perf_counter
from unittest.mock import AsyncMock

import httpx
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app.access import Access, Page
from app.main import app
from app.outline import build, visible
from app.schemas import InspectRequest
from tests.test_backend import mock_http

URL = "https://example.org/diagnostics"
BASE = {"url": URL, "contract": "agent-search/1"}
REQ = InspectRequest(**BASE, query="")


def snapshot(html):
    return build(html, REQ, URL)


def test_code(monkeypatch):
    html = "<h1>Example</h1><pre><code>if x:\n    foo(<b>x</b>)\n    bar()</code></pre>"
    monkeypatch.setattr(
        Access, "get", AsyncMock(return_value=Page(URL, html.encode(), "text/html"))
    )
    with TestClient(app) as c:
        item = c.post("/inspect", json=dict(BASE, query="foo")).json()["outline"][0]
        content = c.post("/open", json=dict(BASE, slice_id=item["slice_id"])).json()[
            "content"
        ]
    assert "if x:\n    foo(x)\n    bar()" in content


def test_prose_overlap():
    text = (
        "A complete sentence. " * 150
        + "The request shall not be allowed unless a timely appeal was received. " * 15
    )
    snap = snapshot("<p>" + text + "</p>")
    chunks = [visible(x) for x in snap.events]
    assert len(chunks) > 1
    assert chunks[0].endswith("A complete sentence. ")
    assert chunks[1].startswith("A complete sentence. ")
    assert all(len(c) <= 3200 and c.rstrip().endswith(".") for c in chunks)
    assert len({p.info.title for p in snap.pieces.values()}) == len(chunks)


@pytest.mark.parametrize("boundary", [" ", "</p><p>"])
def test_distinct_periods(boundary):
    snap = snapshot(
        "<h1>Rent limits</h1><p>Effective 2027-01-01. Rent is 7."
        + boundary
        + "Effective 2025-01-01 until 2026-12-31. Rent is 5.</p>"
    )
    for day, expected in [
        ("15 December 2026", "2025-01-01"),
        ("2027-02-01", "2027-01-01"),
    ]:
        outline = snap.preview("rent limits on " + day).outline
        assert len(outline) == 2 and expected in outline[0].title
        assert expected in snap.lookup(outline[0].slice_id).body


def test_generic_label():
    assert (
        "Reporting period"
        in snapshot("<h1>Details</h1><p>Reporting period:</p><p>2023</p>")
        .preview("")
        .outline[0]
        .title
    )


@pytest.mark.parametrize(
    "validator,field,value",
    [
        ("ETag", "if-none-match", '"v1"'),
        ("Last-Modified", "if-modified-since", "Mon, 01 Jan 2024 00:00:00 GMT"),
    ],
)
def test_conditional_open(monkeypatch, validator, field, value):
    seen = []

    def handler(request):
        seen.append(request.headers.get(field))
        if len(seen) == 2:
            return httpx.Response(304)
        if len(seen) == 1:
            return httpx.Response(200, headers={validator: value}, text="original")
        return httpx.Response(
            200, headers={"Cache-Control": "no-store", validator: value}, text="changed"
        )

    mock_http(monkeypatch, handler)
    base = dict(BASE, url=URL + "/" + field)
    with TestClient(app) as client:
        item = client.post("/inspect", json=dict(base, query="")).json()["outline"][0]
        req = dict(base, slice_id=item["slice_id"])
        assert client.post("/open", json=req).json()["content"] == "original"
        assert client.post("/open", json=req).json()["error"]["code"] == "not_found"
        client.post("/inspect", json=dict(base, query=""))
    assert seen == [None, value, value, None]


def test_table_context(monkeypatch):
    html = (
        "<h1>Report</h1><table><caption>Regional inventory</caption><tr><th>District</th><th>2024 units</th></tr>"
        + "".join(
            f"<tr><td>Region {i}</td><td>{i + 200}</td></tr>" for i in range(3000)
        )
        + "</table>"
    )

    def handler(request):
        if request.headers.get("if-none-match") == '"table"':
            return httpx.Response(304)
        return httpx.Response(
            200,
            headers={"ETag": '"table"', "Content-Type": "text/html"},
            content=html.encode(),
        )

    mock_http(monkeypatch, handler)
    base = dict(BASE, url=URL + "/regional")
    with TestClient(app) as client:
        start = perf_counter()
        inspected = client.post("/inspect", json=dict(base, query="Region 2467"))
        mid = perf_counter()
        rows = [item for item in inspected.json()["outline"] if item["kind"] == "table"]
        assert len(rows) > 1 and len(set(item["title"] for item in rows)) == len(rows)
        assert "Region 2467" in rows[0]["title"]
        opened = client.post("/open", json=dict(base, slice_id=rows[0]["slice_id"]))
        end = perf_counter()
    assert "Region 2467 | 2667" in opened.json()["content"]

    def tokens(text):
        return len(re.findall(r"\w+|[^\w\s]", text))

    full = tokens(BeautifulSoup(html, "html.parser").get_text(" ", strip=True))
    used = tokens(inspected.text) + tokens(opened.text)
    print(
        f"3000 rows: inspect {(mid - start) * 1000:.1f}ms, open {(end - mid) * 1000:.1f}ms; lexical tokens {full} -> {used}, reduction {1 - used / full:.1%}"
    )
    assert used < full * 0.30


def test_carry_date_and_id_across_reordering():
    snap = snapshot(
        "<h1>Rules</h1><p>Effective 2025-01-01. "
        + "First rule. " * 500
        + "</p><p>Effective 2027-01-01. Second rule.</p>"
    )
    first = snap.preview("rule on 2025-07-01").outline
    second = snap.preview("rule on 2027-07-01").outline
    assert {p.slice_id for p in first} == {p.slice_id for p in second}
    assert all(
        "2025-01-01" in p.title
        for p in first
        if "First rule" in snap.lookup(p.slice_id).body
    )
    assert "2027-01-01" in second[0].title


def test_validator_does_not_cross_account_scope(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request.headers.get("if-none-match"))
        return httpx.Response(200, headers={"ETag": '"public"'}, text="text")

    mock_http(monkeypatch, handler)
    url = URL + "/scope"
    with TestClient(app) as client:
        base = dict(BASE, url=url, query="")
        client.post("/inspect", json=base)
        client.post(
            "/inspect",
            json=dict(
                base,
                account=dict(username="fixture", password="", cookie="", login_url=url),
            ),
        )
        client.post("/inspect", json=base)
    assert seen == [None, None, '"public"']

import asyncio
from unittest.mock import AsyncMock

import pytest
from bs4 import Tag

from app.access import Access, Page
from app.outline import build, load_snapshot
from app.schemas import InspectRequest, OpenRequest

URL = "https://example.org/report"
BASE = dict(contract="agent-search/1", url=URL)
REQ = InspectRequest(**BASE, query="")


def parse(html):
    return build(html, REQ, URL)


def test_optional_login():
    form = "<form>Sign in<input type=password></form>"
    snap = parse(form + "<main><article><p>Public report.</p></article></main>")
    assert snap.pieces and not snap.warnings
    assert (
        parse("<main>Sign in to read the full report." + form + "</main>")
        .warnings[0]
        .code
        == "login_required"
    )


def test_open_after_nonce_change(monkeypatch):
    def page(n):
        return Page(
            URL,
            f'<script nonce="{n}"></script><input type=hidden value="{n}"><h1>Facts</h1><p>42</p>'.encode(),
            "text/html",
        )

    monkeypatch.setattr(Access, "get", AsyncMock(side_effect=[page(1), page(2)]))
    uid = next(iter(asyncio.run(load_snapshot(REQ)).pieces))
    snap = asyncio.run(load_snapshot(OpenRequest(**BASE, slice_id=uid)))
    p = snap.lookup(uid)
    assert str(snap.events[p.start : p.stop][-1]) == "42"


def test_paragraphs():
    paragraphs = [str(i) + "a" * 1450 for i in range(6)]
    snap = parse("<h1>Report</h1>" + "".join(f"<p>{x}</p>" for x in paragraphs))
    assert len(snap.pieces) == 3
    assert all(p.info.tokens <= 800 for p in snap.pieces.values())
    assert [str(x) for x in snap.events if not isinstance(x, Tag)] == paragraphs


def test_table_ranges():
    rows = [str(i) + "x" * 800 for i in range(10)]
    snap = parse(
        "<table><caption>Sales</caption><thead><tr><th>USD</th></tr></thead><tbody>"
        + "".join(f"<tr><td>{x}</td></tr>" for x in rows)
        + "</tbody></table>"
    )
    assert len(snap.pieces) > 1
    values = []
    for p in snap.pieces.values():
        assert p.info.tokens <= 800 and p.info.kind == "table"
        (table,) = snap.events[p.start : p.stop]
        assert table.th.text == "USD" and table.caption.text == "Sales"
        values.extend(x.text for x in table.find_all("td"))
    assert values == rows


def test_chrome_and_notes():
    snap = parse(
        '<nav>Menu</nav><svg class="icon"><title>Search</title></svg><main>Facts</main><footer>Copyright<div class="notice">Amended</div><ol class="footnotes"><li>Excludes fees</li></ol></footer>'
    )
    assert [str(x) for x in snap.events] == ["Facts", "Amended", "Excludes fees"]


def test_body_ranking():
    snap = parse("<h2>First</h2>Prices<h2>Second</h2>Inventory")
    assert snap.preview("inventory").outline[0].title == "Second"
    assert snap.preview("First").outline[0].title == "First"


def test_shell_with_menu():
    assert (
        parse(
            "<nav>"
            + "Menu " * 100
            + '</nav><main id="app">Loading...</main><script src="app.js"></script>'
        )
        is None
    )


@pytest.mark.parametrize(
    "mime,body",
    [
        ("text/plain", "Literal <b>facts</b>"),
        ("text/markdown", "# Facts\n\nDetails"),
        ("application/json", '{"key":"<b>facts</b>"}'),
    ],
)
def test_documents(monkeypatch, mime, body):
    monkeypatch.setattr(
        Access,
        "get",
        AsyncMock(return_value=Page(URL, body.encode(), mime + "; charset=utf-8")),
    )
    snap = asyncio.run(load_snapshot(REQ))
    p = next(iter(snap.pieces.values()))
    if mime == "text/markdown":
        assert p.info.title == "Facts" and str(snap.events[-1]) == "Details"
    else:
        assert str(snap.events[0]) == body


def test_inline_paragraph_boundary():
    snap = parse(
        "<p>" + "a" * 3000 + "</p><p>Do <strong>not</strong> " + "b" * 300 + "</p>"
    )
    p = next(iter(snap.pieces.values()))
    assert p.stop == 1


def test_gated_replies():
    snap = parse(
        "<main><p>My pump trips after 20 minutes.</p><div>Sign in to view 14 replies</div></main>"
    )
    assert any(w.code == "login_required" for w in snap.warnings)


def test_footer_direct_notice():
    snap = parse(
        "<p>Fees</p><footer>Notice: Rates expire tomorrow.<a>Privacy</a></footer>"
    )
    assert [str(x) for x in snap.events] == ["Fees", "Notice: Rates expire tomorrow."]


def test_oversize_row():
    value = "x" * 7400
    snap = parse(
        "<table><tr><th>Evidence</th></tr><tr><td>" + value + "</td></tr></table>"
    )
    assert all(p.info.tokens <= 800 for p in snap.pieces.values())
    assert "".join(t.td.text for t in snap.events) == value
    assert all(t.th.text == "Evidence" for t in snap.events)

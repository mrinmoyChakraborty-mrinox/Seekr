"""Compact outlines must leave cached pieces and /open evidence intact."""

from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app.access import Access, Page
from app.main import app
from app.outline import build, select_outline
from app.schemas import InspectRequest

URL = "https://example.org/outline"
BASE = dict(contract="agent-search/1", url=URL)


def snapshot(html):
    return build(html, InspectRequest(**BASE, query=""), URL)


def test_adaptive_limits_and_refinement():
    snap = snapshot(
        "".join(f"<h2>Part {i}</h2><p>Common word key{i}.</p>" for i in range(80))
    )
    original = list(snap.pieces)
    for query in ("", "missing", "common"):
        assert len(snap.preview(query).outline) == 15
    target = snap.preview("key79")
    assert len(target.outline) == 6
    assert target.outline[0].slice_id == original[-1]
    assert any(w.code == "partial" for w in target.warnings)
    assert list(snap.pieces) == original
    assert snap.preview("key0").outline[0].slice_id == original[0]
    assert "key79" in snap.lookup(original[-1]).body


def test_two_strong_matches_keep_alternatives():
    snap = snapshot(
        "<h2>First</h2>margin<h2>Second</h2>margin" + "<h2>Notes</h2>other" * 20
    )
    assert len(snap.preview("margin").outline) == 10


def test_complementary_evidence_survives():
    rows = [(i, 100 - i, {"alpha"}) for i in range(22)]
    rows.append((22, 1, {"beta"}))
    result = select_outline(rows)
    assert result[:3] == [0, 1, 2] and 22 in result and len(result) == 15


def test_compact_title_and_cache():
    snap = snapshot(
        "<h1>"
        + "General " * 12
        + "Inventory "
        + "report " * 15
        + "</h1><p>Effective 2025-06-01. Policy applies.</p>"
    )
    piece = next(iter(snap.pieces.values()))
    original = piece.info.title
    title = snap.preview("inventory").outline[0].title
    assert len(title) <= 120 and "Inventory" in title and "2025-06-01" in title
    assert original == piece.info.title


def test_filtered_slices_still_open(monkeypatch):
    html = "".join(
        f"<h2>Policy {i}</h2><p>Clause{i} must not be removed.</p>" for i in range(32)
    )
    monkeypatch.setattr(
        Access,
        "get",
        AsyncMock(return_value=Page(URL, html.encode(), "text/html", reusable=True)),
    )
    with TestClient(app) as client:

        def inspect(query):
            return client.post("/inspect", json=dict(BASE, query=query)).json()[
                "outline"
            ]

        last = inspect("Clause31")[0]["slice_id"]
        assert last not in {r["slice_id"] for r in inspect("Clause0")}
        opened = client.post("/open", json=dict(BASE, slice_id=last)).json()
        assert opened["content"] == "Policy 31\nClause31 must not be removed."


def test_wider_outline_is_opt_in(monkeypatch):
    snap = snapshot(
        "".join(
            f"<h2>Part {i}</h2><p>Common word key{i}. {'margin' if i < 2 else ''}</p>"
            for i in range(80)
        )
    )
    for query, small, large in [
        ("key79", 6, 20),
        ("margin", 10, 30),
        ("common", 15, 40),
    ]:
        monkeypatch.delenv("SEEKR_WIDE_OUTLINE", raising=False)
        compact = snap.preview(query)
        monkeypatch.setenv("SEEKR_WIDE_OUTLINE", "1")
        wide = snap.preview(query)
        assert len(compact.outline) == small and len(wide.outline) == large
        assert compact.outline[0] == wide.outline[0]
        assert len(wide.model_dump_json().encode()) <= 65536
        assert all(snap.lookup(row.slice_id) for row in wide.outline)
    assert len(snap.preview("common and word").outline) == 40

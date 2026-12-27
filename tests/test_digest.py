import asyncio

from app.access import Access, Page
from app.evidence import open_page
from app.outline import load_snapshot
from app.schemas import InspectRequest, OpenRequest

URL = "https://example.org/opinion"
QUERY = "right to effective assistance of counsel in removal proceedings"
ANSWER = "We hold there is no right to effective assistance of counsel in removal proceedings."
FILLER = "<p>" + "The agency record was reviewed by the court. " * 60 + "</p>"
HTML = ("<h1>Rafiyev v. Mukasey, right to counsel</h1><p>Print. Copy citation.</p>"
        "<h2>Opinion</h2>" + FILLER * 8 + f"<p>{ANSWER}</p>" + FILLER * 8)


def test_first_entry_opens_the_evidence(monkeypatch):
    async def get(self, url, **kwargs):
        return Page(url, HTML.encode(), "text/html")

    monkeypatch.setattr(Access, "get", get)

    async def run():
        req = InspectRequest(contract="agent-search/1", url=URL, query=QUERY)
        snap = await load_snapshot(req)
        first = snap.preview(QUERY).outline[0]
        opened = await open_page(
            OpenRequest(contract="agent-search/1", url=URL, slice_id=first.slice_id)
        )
        return first, opened, sum(p.info.tokens for p in snap.pieces.values())

    first, opened, total = asyncio.run(run())
    assert first.slice_id.startswith("digest-") and len(first.slice_id) <= 200
    assert ANSWER in opened.content and opened.slice_id == first.slice_id
    assert first.tokens <= total * 2 // 5

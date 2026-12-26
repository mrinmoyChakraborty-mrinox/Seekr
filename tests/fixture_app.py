"""Offline wiring only. No production search, extraction, or network."""

from contextlib import asynccontextmanager
from unittest.mock import patch

from fastapi import FastAPI

from app.access import Access, Page
from app.main import create_app
from app.outline import inspect_page, load_snapshot
from app.schemas import FindResponse, OpenResponse

URL = "https://example.org/test"
HTML = b"<h1>Guide</h1><p>Sample text.</p>"


async def page(self, url, **kwargs):
    assert url == URL
    return Page(url, HTML, "text/html")


async def find(req):
    return FindResponse(
        results=[dict(url=URL, title="Guide", date=None, trust=1, why="Test fixture")]
    )


async def opened(req):
    piece = (await load_snapshot(req)).lookup(req.slice_id)
    return OpenResponse(
        slice_id=piece.info.slice_id,
        kind=piece.info.kind,
        content="Sample text.",
        date=None,
        warnings=[],
    )


@asynccontextmanager
async def lifespan(api: FastAPI):
    with patch.object(Access, "get", page):
        yield


app = create_app(find, opened, inspect_page)
app.router.lifespan_context = lifespan

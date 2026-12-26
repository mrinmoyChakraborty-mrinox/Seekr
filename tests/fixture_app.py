"""Offline smoke test with fixture discovery and page fetching."""

from contextlib import asynccontextmanager
from unittest.mock import patch

from fastapi import FastAPI

from app.access import Access, Page
from app.main import create_app
from app.schemas import FindResponse

URL = "https://example.org/test"
HTML = b"<h1>Guide</h1><p>Sample text.</p>"


async def page(self, url, **kwargs):
    assert url == URL
    return Page(url, HTML, "text/html")


async def find(req):
    return FindResponse(
        results=[dict(url=URL, title="Guide", date=None, trust=1, why="Test fixture")]
    )


@asynccontextmanager
async def lifespan(api: FastAPI):
    with patch.object(Access, "get", page):
        yield


app = create_app(find=find)
app.router.lifespan_context = lifespan

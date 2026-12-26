"""Run all three handlers with only upstream search and page fetches mocked."""

from contextlib import asynccontextmanager
from unittest.mock import patch

from fastapi import FastAPI

from app.access import Access, Page
from app.discovery import find
from app.main import create_app

URL = "https://example.org/test"
HTML = b"<h1>Guide</h1><p>Sample text.</p>"


async def page(self, url, **kwargs):
    assert url == URL
    return Page(url, HTML, "text/html")


@asynccontextmanager
async def lifespan(api: FastAPI):
    rows = [dict(url=URL, title="Guide", score=1, content="Test fixture")]
    with (
        patch.object(Access, "get", page),
        patch("app.discovery.public_search", return_value=rows),
    ):
        yield


app = create_app(find=find)
app.router.lifespan_context = lifespan

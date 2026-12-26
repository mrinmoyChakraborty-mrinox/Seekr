"""Extract PDF text in a time-limited child. Never open PDF actions or links."""

import json
import sys
import time
from io import BytesIO

from pypdf import PdfReader

PAGE_LIMIT = 400
TEXT_LIMIT = 4 * 1024 * 1024
TIME_LIMIT = 7.5


def _page_text(page):
    try:
        return page.extract_text(
            extraction_mode="layout", layout_mode_space_vertically=False
        )
    except Exception:
        try:
            return page.extract_text() or ""
        except Exception:
            return ""


def extract(data):
    started = time.monotonic()
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        return {"locked": True}
    pages = []
    remaining = TEXT_LIMIT
    total_pages = len(reader.pages)
    partial = total_pages > PAGE_LIMIT
    for index in range(min(total_pages, PAGE_LIMIT)):
        if time.monotonic() - started > TIME_LIMIT:
            partial = True
            break
        try:
            text = _page_text(reader.pages[index])
        except Exception:
            text = ""
        if not text.strip():
            partial = True
            continue
        if len(text) > remaining:
            text = text[:remaining]
            partial = True
            pages.append((index + 1, text))
            remaining = 0
            break
        pages.append((index + 1, text))
        remaining -= len(text)
    return {"pages": pages, "partial": partial or not pages}


if __name__ == "__main__":
    print(json.dumps(extract(sys.stdin.buffer.read()), ensure_ascii=True))

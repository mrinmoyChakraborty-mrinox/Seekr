"""Extract PDF text in a time-limited child. Never open PDF actions or links."""

import json
import sys
from io import BytesIO

from pypdf import PdfReader


def extract(data):
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        return {"locked": True}
    pages = []
    remaining = 4 * 1024 * 1024
    partial = len(reader.pages) > 400
    for index, page in enumerate(reader.pages):
        if index >= 400:
            break
        try:
            text = page.extract_text(
                extraction_mode="layout", layout_mode_space_vertically=False
            )
        except Exception:
            text = ""
        if not text.strip():
            partial = True
            continue
        if len(text) > remaining:
            partial = True
            break
        pages.append((index + 1, text))
        remaining -= len(text)
    return {"pages": pages, "partial": partial or not pages}


if __name__ == "__main__":
    print(json.dumps(extract(sys.stdin.buffer.read()), ensure_ascii=True))

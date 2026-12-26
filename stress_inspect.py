"""Stress test /inspect on real pages. Run from the project root: python stress_inspect.py"""

import asyncio
import time

from bs4 import Tag

from app.outline import load_snapshot
from app.schemas import InspectRequest

# (name, url, query, what should happen)
CASES = [
    ("Pricing page", "https://developers.cloudflare.com/workers/platform/pricing/",
     "Workers paid plan minimum monthly charge", "price in top slice"),
    ("Big tables", "https://en.wikipedia.org/wiki/List_of_HTTP_status_codes",
     "429 too many requests", "429 in top slice"),
    ("Huge plain text", "https://www.rfc-editor.org/rfc/rfc9110.txt",
     "retry-after header", "partial warning is likely"),
    ("JavaScript", "https://quotes.toscrape.com/js/", "Einstein quote", "quote text"),
    ("Slow JavaScript", "https://quotes.toscrape.com/js-delayed/", "Einstein quote",
     "quotes, or a partial warning"),
    ("Login page", "https://quotes.toscrape.com/login", "quotes", "login_required"),
    ("Missing page", "https://httpbin.org/status/404", "x", "not_found"),
    ("PDF", "https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf",
     "dummy", "unsupported for now"),
    ("Private address", "http://127.0.0.1:8787/docs", "x", "blocked"),
]


def text_of(snap, slice_id):
    piece = snap.lookup(slice_id)
    parts = snap.events[piece.start:piece.stop]
    return " ".join(
        p.get_text(" ", strip=True) if isinstance(p, Tag) else str(p).strip() for p in parts
    )


async def run(name, url, query, expected):
    print(f"\n=== {name} | expected: {expected}")
    start = time.perf_counter()
    try:
        req = InspectRequest(contract="agent-search/1", url=url, query=query)
        async with asyncio.timeout(19):
            snap = await load_snapshot(req)
        reply = snap.preview(query)
        total = sum(s.tokens for s in reply.outline)
        print(f"{time.perf_counter() - start:.1f}s | slices: {len(reply.outline)} | "
              f"listed tokens: {total} | warnings: {[w.code for w in reply.warnings]}")
        if reply.outline:
            top = reply.outline[0]
            print(f"top: {top.title} ({top.tokens} tokens)")
            print("text:", text_of(snap, top.slice_id)[:3000])
    except Exception as exc:
        code = getattr(exc, "code", type(exc).__name__)
        print(f"{time.perf_counter() - start:.1f}s | error: {code}")


async def main():
    for case in CASES:
        await run(*case)


asyncio.run(main())

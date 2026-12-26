"""Run with python -m tests.windows_probe [probe]. Live mode makes five Tavily requests."""

import asyncio
import sys
import time
from pathlib import Path

import httpx
import uvicorn

from app.discovery import usage

QUERIES = [
    "Python list sorting documentation",
    "Cloudflare Workers pricing",
    "NASA Mars rover missions",
    "Boeing 2018 annual report",
    "Kolkata metro route map",
]


async def main():
    server = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=8787))
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(30):
            while not server.started:
                if task.done():
                    return await task
                await asyncio.sleep(0.05)
        async with httpx.AsyncClient(timeout=21, trust_env=False) as client:
            for query in QUERIES:
                start = time.perf_counter()
                try:
                    response = await client.post(
                        "http://127.0.0.1:8787/find",
                        json=dict(
                            contract="agent-search/1",
                            query=query,
                            role=None,
                            freshness=None,
                        ),
                    )
                    data = response.json()
                    print(
                        query,
                        response.status_code,
                        data.get("error", {}).get("code"),
                        len(data.get("results", [])),
                        round(1000 * (time.perf_counter() - start)),
                        usage,
                    )
                except Exception as exc:
                    print(query, type(exc).__name__)
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    if sys.argv[1:] == ["probe"]:
        asyncio.run(main())
    elif not sys.argv[1:]:
        import pytest

        sys.exit(pytest.main([str(Path(__file__).parent), "-q"]))
    else:
        sys.exit("Usage: python -m tests.windows_probe [probe]")

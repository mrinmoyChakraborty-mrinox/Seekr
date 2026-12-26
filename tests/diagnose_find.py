"""Public search diagnostics. --rewrite runs the full C09 path in a fresh process."""
import asyncio
import json
import os
import sys

from dotenv import dotenv_values

from app.discovery import ENV_FILE, public_search, find, usage
from app.schemas import FindRequest
from app.ranking import normalize, rank


def main(query, role=None, mode=None):
    key = os.getenv("TAVILY_API_KEY") or dotenv_values(
        ENV_FILE, encoding="utf-8-sig", interpolate=False
    ).get("TAVILY_API_KEY")
    if role == "--rewrite":
        role, mode = None, role
    if mode == "--rewrite":
        details = {}
        request = FindRequest(contract="agent-search/1", query=query,
                              role=role or None, freshness=None)
        response = asyncio.run(asyncio.wait_for(find(request, diagnostic=details), 19))
        details["second_search_attempts"] = usage["rewrite_requests"]
        details["final"] = [str(row.url) for row in response.results]
        output = json.dumps(details, indent=2)
        print(output.replace(key, "[redacted]") if key else output)
        return
    rows = public_search(normalize(query), "basic")
    trace = {}
    rank(rows, query, role, trace=trace)
    for i, row in enumerate(rows):
        url = row.get("url") or ""
        if key:
            url = url.replace(key, "[redacted]")
        print(i+1, ascii(url), json.dumps(trace[i]))
    if not any(d.get("group") == "current_match" for d in trace.values()):
        print("No current query-language documentation match detected. C09 candidate.")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as exc:
        sys.exit("Diagnostic failed: " + type(exc).__name__)

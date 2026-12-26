# ContextLens /find

Python 3.11+. From the repository root, set TAVILY_API_KEY in the project root .env or process environment. The environment takes priority. Do not commit it.

    python -m pip install -r requirements.txt
    python -m pytest tests -q
    python -m uvicorn app.find:app --host 127.0.0.1 --port 8787

The command above serves only /find. For all routes run python -m uvicorn app.main:app --host 127.0.0.1 --port 8787. The shared app already includes the search router. With that port free, python -m tests.windows_probe probe starts the shared app for five live searches that can consume Tavily credits.

Public queries use one Tavily REST search through HTTPX. Quoted queries, freshness limits and queries of nine or more words select advanced depth. Keep app.discovery.usage private. It counts attempts per process, site requests, reported credits, estimates when usage is absent, and failures with unknown cost. Verify billing with the provider.

Supplied sources go directly to the HTTPS benchmark host, never through Tavily. The guarded client requests the exact search URL without adding parameters. Supports same-origin HTML links and JSON arrays or results lists. Only an existing cookie with a matching login origin is used. Same-origin redirects are checked. No password login or JS rendering during discovery. Account-bearing requests without a source are blocked. Recheck against the live site before practice.

Set FIND_WEIGHTS to a JSON object such as {"role":0.3,"exact":0.25}. See app/ranking.py DEFAULTS for all coefficients. Trust is a clipped heuristic. Publication dates determine age. Undated items remain eligible with null dates. Effective dates, expiry, status keywords and explicit versions are hints from search results. Confirm amendments and suspensions during inspection.

The test suite compares provider order with ranked order on five deliberately reversed synthetic pairs. This is a regression check only. Evaluate on independent queries before choosing a more complex ranker.

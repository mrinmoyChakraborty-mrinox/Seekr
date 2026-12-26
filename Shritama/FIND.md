# ContextLens /find

Python 3.11+. From the repository root, set TAVILY_API_KEY in the process environment through your secret manager. Do not commit it.

    python -m pip install -r requirements-find.txt
    python -B -m unittest discover -s tests
    python -m uvicorn app.find:app --host 127.0.0.1 --port 8787

For the shared app, import router from app.find and call app.include_router(router). Disable slash redirects in the shared app. This standalone app serves only /find.

Public queries use one Tavily SDK search. Quoted queries, freshness limits and queries of nine or more words select advanced depth. Keep app.discovery.usage private. It counts attempts per process, site requests, reported credits, estimates when usage is absent, and failures with unknown cost. SDK retries and actual billing require provider verification.

Supplied sources go directly to the HTTPS benchmark host, never through Tavily. Assumes GET with q unless q, query or search is already present. Supports same-origin HTML links and JSON arrays or results lists. Only an existing cookie with a matching login origin is used. No password login, redirects or JS rendering. Recheck against the live site before practice.

Set FIND_WEIGHTS to a JSON object such as {"role":0.3,"exact":0.25}. See app/ranking.py DEFAULTS for all coefficients. Trust is a clipped heuristic. Publication dates determine age. Undated items remain eligible with null dates. Effective dates, expiry, status keywords and explicit versions are hints from search results. Confirm amendments and suspensions during inspection.

The test suite compares provider order with ranked order on five deliberately reversed synthetic pairs. This is a regression check only. Evaluate on independent queries before choosing a more complex ranker.

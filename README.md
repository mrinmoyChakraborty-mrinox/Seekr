# ContextLens backend

This package covers FastAPI integration and inspection. Merge app/, tests/ and requirements.txt into the team project, preserving teammates’ files. Keep the original AGENTS.md. The contract was checked against all four tabs of the [Flame guide](https://hack.produck.dev/flame/benchmark#contract) on 26 December 2026.

## Run locally

Use Python 3.13 and one Uvicorn worker. Run from the extracted directory.

~~~sh
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m pytest -q
python -m uvicorn app.main:app --host 127.0.0.1 --port 8787
~~~

The browser install is only needed for JavaScript. Visit http://127.0.0.1:8787/docs and try POST /inspect with a permitted public HTML URL.

~~~json
{"contract":"agent-search/1","url":"https://example.org/","query":"Example"}
~~~

## Team handoff

| Owner | Function to supply | Contract |
| --- | --- | --- |
| Discovery | app/discovery.py, async find(req: FindRequest) -> FindResponse | Return up to ten ordered Result models. Preserve source.search_url. Never send account to an external provider. |
| Extraction | app/slices.py, async open_slice(req: OpenRequest) -> OpenResponse | Reuse the snapshot interface below. Echo the exact ID and return warnings and a date or null. |
| Integration | app/main.py | Wire one callback at a time and rerun the tests. Missing callbacks return unsupported. |

Import the types from app.schemas. Raise Failure("not_found") for an unknown slice or Failure("blocked") for denied access. The server uses fixed public messages. Keep credentials, URLs and provider errors out of logs. After both modules arrive, replace the final app assignment in app/main.py with the following wiring. Import statements belong with the other imports.

~~~python
from .discovery import find
from .slices import open_slice

app = create_app(find=find, open_slice=open_slice)
~~~

The extraction owner can call **snap = await load_snapshot(req)** from app.outline, then **piece = snap.lookup(req.slice_id)**. The exact DOM range is **snap.events[piece.start:piece.stop]**. Tag objects preserve headings, tables and figures. NavigableString objects represent prose. Use piece.info.kind and snap.warnings. Lookup fails for an unknown ID. Never select the first available slice as a substitute. The snapshot is recomputed on each request, so a changing page may require another inspection.

## What each module does

1. **schemas.py** defines strict Pydantic models. Required nullable values such as role must appear. Omit unused source and account objects. Dates are validated against the calendar. Unknown fields and invalid types produce sanitized errors.
2. **main.py** registers the three JSON routes without slash redirects. Each handler has a 19-second deadline, including large sources. It checks the UTF-8 body against 64 KiB for find and inspect or 256 KiB for open. Oversized teammate replies are rejected. Wrong echoed IDs fail.
3. **access.py** checks HTTP(S) syntax, rejects userinfo, resolves every hop and rejects mixed or nonpublic address sets. HTTPX connects directly to a checked IP with the original Host and TLS name. No environment proxy, automatic redirects or shared cookie jar. Each hop has a six-second HTTPX inactivity timeout. At most five redirects and 8 MiB of identity-encoded HTML per response are supported. 404/410 become not_found, 401 raises a login warning and 403 becomes blocked after any permitted retry. Timeouts and upstream failures return internal.
4. **Authorization** is request-local. Only HTTPS benchmark token hosts matching the login origin qualify. A supplied name=value cookie is used directly. A login wall permits one same-origin username/password form POST and retry with returned cookies. Cross-origin redirects with an active account are blocked. No arbitrary login flows, interactive challenges or access bypasses are implemented.
5. **outline.py** uses BeautifulSoup to skip scripts and hidden markup, detect common login walls and flag instruction-like text. A heading stack retains the ancestors of h1 through h6. A table or chart gets a separate entry. Previews use the heading path and caption in title. Tokens are estimates at about four characters per token. Query words reorder titles without changing identifiers. The server shortens oversized outlines and adds a partial warning.
6. **Identifiers** bind the requested and final URLs, HTML digest, account scope and DOM range. A process-local secret protects the account fingerprint. Account IDs expire on restart. Query changes preserve IDs. Page changes invalidate them. No snapshot or account is persisted.
7. **render.py** starts Playwright only for likely JS shells. It replays the initial HTML, routes up to 24 requests through guarded HTTPX, allows same-origin GET scripts, styles and data, and blocks service workers and WebSockets. A failed launch yields a partial warning. Sites requiring third-party scripts, POST APIs or unusual shells may remain incomplete. Use isolated browser execution and network egress controls for untrusted sites.

## Verification

The included run-benchmark.sh comes from the [official download](https://hack.produck.dev/flame/run-benchmark.sh). Stop any existing server on port 8787 first. Use Bash with Node 22+ and Python on PATH.

~~~bash
export PORT=8787
export ENGINE_CMD='python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"'
MODE=check QUERY="Python documentation list sorting" bash run-benchmark.sh
~~~

For Windows where Git Bash cannot start, python tests/check.py starts Uvicorn and runs the embedded Node program unchanged in check mode. Set QUERY in the environment for the integrated engine. The separate command python tests/check.py --fixture uses only synthetic search, HTTP content and open replies. It tests routing, actual inspection, ID lookup and wire format. Never use the fixture app for a graded run.

Observed locally with Node 24 and Python 3.13

- python -m pytest -q passed 19 tests with one dependency deprecation warning. ruff check app tests passed.
- Git Bash could not initialize its Windows process environment. The Python launcher ran the official Node check. Fixture mode printed “Engine smoke check passed.” Production stopped at /find because the team handlers were absent.
- HTTP, login and render selection used synthetic tests. Live site fetching was unverified due to restricted DNS. Chromium was absent and Chrome and Edge could not launch here. Actual browser rendering and benchmark login remain unverified.
- No practice or final submission was made. No scores or Produck usage are claimed.

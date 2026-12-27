# Seekr

**Runtime.co · Hack the Flame 2.0 × Quackathon · Search for Agents**

Seekr is a local FastAPI search engine for AI agents. An agent can find a source, inspect its outline and open just the evidence it needs. For example, it can read two years of inventory and current assets from a balance sheet while keeping the column labels and units.

## Practice benchmark

**12 of 55 tasks solved** · **5,826 median tokens per solved task** · 27 December 2026

The [official benchmark](https://hack.produck.dev/flame/benchmark) practice report recorded the following results. Final evaluation uses a separate run.

| Category | Solved | Examples from the run |
|---|---:|---|
| The whole page comes back | 4/15 | Boeing, Costco, Apple and Intel annual filings |
| The link doesn't back the claim | 3/9 | Python generics, standard-library removals and type aliases |
| Pages can give orders | 1/2 | Distinguishing a quoted attack from a live instruction |
| Charts and tables get lost | 4/8 | Starbucks, IBM and Microsoft financial tables, plus IANA HTTP status codes |
| Locked pages look empty | 0/1 | |
| Old pages win | 0/6 | |
| Spam looks like an answer | 0/1 | |
| Everyone gets the same results | 0/4 | |
| One answer needs many pages | 0/9 | |

## How Seekr works

```mermaid
flowchart LR
    Q[Agent query] --> F[POST /find]
    F --> S[Ranked sources]
    S --> I[POST /inspect]
    I --> O[Ranked outline]
    O --> R[POST /open]
    R --> E[Selected evidence]
```

| Endpoint | Purpose | Status |
|---|---|---|
| `POST /find` | Discover and rank sources | Integrated |
| `POST /inspect` | Return a compact page outline | Integrated |
| `POST /open` | Retrieve the selected section, table or chart | Integrated |

For annual-report queries, Seekr checks the filing period and favors matching SEC documents over quarterly results. On long pages, the first outline entry can combine up to five relevant passages from that page. The agent can still open each original slice separately.

## Features

- **Efficient context:** sections are split at approximately 800 estimated tokens; long tables are split into row groups with repeated headers.
- **Relevant discovery:** Tavily for public search; the supplied benchmark search URL for scoped discovery. Results are ranked using query relevance, role, freshness, source-quality signals and duplication checks.
- **Targeted inspection:** outlines contain titles, kinds, stable slice IDs and estimated token counts. Ranking considers body text, title matches, rare terms and phrases.
- **Precise evidence:** open returns only the requested slice, including table captions and pipe-separated cells, and rejects unknown or stale IDs.
- **Multiple formats:** HTML, XHTML, plain text, Markdown, JSON and text-based PDFs.
- **JavaScript support:** HTTPX first, with sandboxed Playwright when a page appears to need rendering. Incomplete rendering produces a warning.
- **Access and safety:** private address blocking, checked redirects, request-local benchmark account scope, sanitized error replies and heuristic injection detection.

## Quick start

Requirements: Python 3.11+ (tested with 3.13), a Tavily API key for public search, and optionally Chromium for JavaScript pages. The official benchmark runner also needs Bash and Node.js 22+.

Clone the repository or work from your existing checkout.

```bash
git clone https://github.com/mrinmoyChakraborty-mrinox/Seekr.git
cd Seekr
python -m venv .venv
```

**Windows PowerShell (from the project root)**

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

**Linux / macOS / WSL (from the project root)**

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
```

Create a file named `.env` in the repository root with your own key:

```dotenv
TAVILY_API_KEY=your_actual_key_here
```

An existing process environment value takes precedence over `.env`. The key is required only for public discovery, not offline tests or permitted benchmark-source discovery. Never commit credentials or private benchmark handles. The optional process environment variable `CONTEXTLENS_CONTACT` can contain a genuine public project URL or operator contact for the HTTP User-Agent.

Start the server.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8787
```

On Linux, macOS or WSL with the environment activated, use `python -m uvicorn app.main:app --host 127.0.0.1 --port 8787`.

Interactive API documentation: <http://127.0.0.1:8787/docs>

## HTTP API

All requests are JSON POST calls to `http://127.0.0.1:8787` and include `"contract": "agent-search/1"`. Omit unused optional objects. Requests use the paths shown below without trailing slashes.

| Route | Required fields in addition to contract | Success response | Max response bytes |
|---|---|---|---:|
| `/find` | `query`, `role`, `freshness` | `results` (up to 10) | 65,536 |
| `/inspect` | `url`, `query` | `outline` (up to 200), `warnings` | 65,536 |
| `/open` | `url`, `slice_id` | `slice_id`, `kind`, `content`, `date`, `warnings` | 262,144 |

The server currently uses a 19-second handler deadline. Token counts are estimates. Trust scores are ranking heuristics, not calibrated probabilities.

### 1. Discover a source

```json
{
  "contract": "agent-search/1",
  "query": "Python documentation list sorting",
  "role": "engineering",
  "freshness": null
}
```

Each result contains a URL, title, publication date or null, trust score and a short ranking explanation. Set `role` to null for an unspecified role. For a freshness limit, use an object such as `{"max_age_days": 30}`.

The optional `source` object contains `search_url`. When present, the engine fetches that exact permitted HTTPS benchmark URL through its guarded client. It does not append query parameters or forward the request to Tavily. See [FIND.md](FIND.md) for the ranking configuration and provider details.

### 2. Inspect a source

```json
{
  "contract": "agent-search/1",
  "url": "https://docs.python.org/3/howto/sorting.html",
  "query": "list sorting"
}
```

The response contains an outline. Each item has a `slice_id`, `kind` (`section`, `table` or `chart`), `title` and `tokens`. Select an ID returned for the same URL and access scope.

### 3. Open selected evidence

```json
{
  "contract": "agent-search/1",
  "url": "https://docs.python.org/3/howto/sorting.html",
  "slice_id": "replace-with-an-id-returned-by-inspect"
}
```

The server returns the selected content, slice ID, kind, publication date and warnings. The date is `null` when no reliable publication date is available. If a page changes and an ID becomes invalid, repeat `/inspect` to obtain a fresh ID.

### Run the complete workflow

With the server running and a valid Tavily key configured, run this Python example in another terminal or Python session. It uses the already installed HTTPX dependency.

```python
import httpx

query = "Python documentation list sorting"
base = {"contract": "agent-search/1"}

with httpx.Client(base_url="http://127.0.0.1:8787", timeout=25, trust_env=False) as client:
    def call(path, **fields):
        reply = client.post(path, json={**base, **fields})
        reply.raise_for_status()
        data = reply.json()
        if "error" in data:
            raise RuntimeError(data["error"]["code"])
        return data

    sources = call("/find", query=query, role=None, freshness=None)["results"]
    if not sources:
        raise RuntimeError("No matching sources")

    url = sources[0]["url"]
    inspection = call("/inspect", url=url, query=query)
    if not inspection["outline"]:
        raise RuntimeError(f"No readable slices: {inspection['warnings']}")

    chosen = inspection["outline"][0]
    evidence = call("/open", url=url, slice_id=chosen["slice_id"])
    print(chosen["title"])
    print(evidence["content"])
    print(evidence["warnings"])
```

For permitted authenticated benchmark requests, an optional `account` object carries username, password, login_url and cookie. Use the same account for inspection and opening. Credentials are scoped to the supplied benchmark origin and are never passed as account data to the public search provider. Do not save or log real account payloads.

Warnings use the agreed codes `login_required`, `not_found`, `outdated`, `injection`, `partial` and `other`. Actual detection depends on available evidence. Errors replace the success response, for example:

```json
{"error":{"code":"not_found","message":"Page or slice not found."}}
```

## Testing and benchmark

From the root, with the Python environment activated:

```bash
python -m pytest tests -q
python tests/check.py --fixture
```

The 27 December 2026 local test run returned **355 passed, 1 skipped**. The fixture check uses mocked search and page responses. The practice score above comes from the separate official runner.

To opt in to the actual Chromium test in PowerShell:

```powershell
$env:RUN_CHROMIUM = "1"
.\.venv\Scripts\python.exe -m pytest tests/test_js_listing.py -q -s
Remove-Item Env:RUN_CHROMIUM
```

With the server stopped and a configured Tavily key, run the official local smoke check in Bash with Python and Node.js 22+ in the same environment:

```bash
export PORT=8787
export ENGINE_CMD='python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"'
MODE=check QUERY="Python documentation list sorting" bash run-benchmark.sh
```

If Bash is unavailable, `python tests/check.py` runs the embedded Node smoke-check program with the production server. To change the query, set the `QUERY` environment variable. `python stress_inspect.py` checks live inspection on representative pages. `python -m tests.windows_probe probe` runs five live searches and can consume Tavily credits.

The fixture smoke check does not measure live benchmark performance. Consult the [official benchmark guide](https://hack.produck.dev/flame/benchmark) for practice and final submission instructions. Final attempts require team authorization.

## Project layout

```text
app/
  main.py       Integrated FastAPI application
  find.py       Search router and standalone search entry point
  discovery.py  Benchmark and public search providers
  ranking.py    Search ranking and deduplication
  filings.py    Annual filing and reporting-period selection
  tables.py     Table structure, labels and units
  publication.py Publication-date extraction
  pdf_worker.py Bounded PDF text extraction
  diagnostics.py Request timing and diagnostics
  trace.py      Optional local endpoint traces
  access.py     Guarded HTTP fetching and scoped accounts
  render.py     Sandboxed Playwright rendering
  outline.py    Parsing, slicing, ranking and snapshot lookup
  evidence.py   Selected-slice extraction
  schemas.py    Shared request and response models
  responses.py  Deadlines, byte limits and sanitized errors
tests/          Offline fixtures, regression and integration tests
FIND.md         Detailed discovery configuration
AGENTS.md       Shared project instructions
requirements.txt
pytest.ini
run-benchmark.sh
stress_inspect.py
```

## Limitations and next steps

- Text PDFs use a time-limited pypdf worker with page labels. Extraction stops at 400 pages or 4 Mi characters. Scanned images need OCR. Encrypted files are blocked.
- Anonymous pages can reuse bounded in-memory snapshots after conditional HTTP validation or identical content. Account requests and scoped benchmark hosts bypass these caches.
- Repeated slice titles have document-order part numbers. Long prose can overlap by one short sentence. Table slices repeat headers and can show a matching row label. Explicit effective dates and expiration dates influence ranking.
- Run `python -m pytest tests/test_inspect_diagnostics.py -qs` for offline timing and context diagnostics. The synthetic table test counts words and punctuation in visible source text and both JSON responses using the same tokenizer. This is not a model-specific token count.
- Login and injection detection are heuristic; page text is treated as untrusted evidence.
- Pages requiring third-party JavaScript, unusual login flows or dynamic resources may be incomplete. Browser sandbox protection remains enabled.
- Token counts approximate four characters per token; context savings have not been measured across the benchmark.
- Slice IDs are tied to source content, URL and access scope. Changes and process restarts for account-bound IDs may require a new inspection.

## Team

- **Mrinmoy Chakraborty** - Backend, integration and `/inspect`
- **Shritama Raha** - `/find` and evaluation
- **Jeet Routh** - `/open` and safety

Built for the 24-hour Hack the Flame 2.0 x Quackathon hackathon.

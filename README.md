# Seekr

**Search built for AI agents: find the source, see its shape, read only what matters.**

Agents waste context when they load whole web pages to find one fact. Seekr is a local HTTP server that lets an agent work in three small steps instead.

```text
query ──► /find ──► ranked sources
                        │
                        ▼
                    /inspect ──► page outline with token counts
                                     │
                                     ▼
                                  /open ──► the one slice needed
```

Built for the **Search for Agents** challenge at Hack the Flame 2.0 × Quackathon.

## Status

| Endpoint | Purpose | State |
|---|---|---|
| `POST /find` | Discover and rank sources | Integrated, see [FIND.md](FIND.md) |
| `POST /inspect` | Outline a page without returning all of it | Working |
| `POST /open` | Return the selected evidence | Integrated |

## Features

- **Small slices.** Long sections are split at about 800 estimated tokens, and table headers are repeated.
- **Stable slice IDs.** IDs come from page content, so changing page tokens don't break them.
- **Query-aware outline.** Slices are ranked by title and body text.
- **JavaScript pages.** Playwright renders pages when static HTML isn't enough.
- **Several formats.** HTML, plain text, Markdown and JSON.
- **Warnings.** Flags login walls, partial content and some common prompt-injection phrases.
- **Network safety.** Blocks private and local addresses, and checks every redirect.

## Quick start

You need Python 3.11 or newer (tested on 3.13).

```bash
git clone https://github.com/mrinmoyChakraborty-mrinox/seekr.git
cd seekr
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m uvicorn app.main:app --host 127.0.0.1 --port 8787
```

Interactive API docs: <http://127.0.0.1:8787/docs>

## Try it

```bash
curl -X POST http://127.0.0.1:8787/inspect \
  -H "Content-Type: application/json" \
  -d '{"contract":"agent-search/1","url":"https://quotes.toscrape.com/js/","query":"quotes"}'
```

Example response:

```json
{
  "outline": [
    {
      "slice_id": "763f8acfebfbe974d2983826630b28af",
      "kind": "section",
      "title": "Quotes to Scrape",
      "tokens": 367
    }
  ],
  "warnings": []
}
```

For POST /open, pass the same contract, URL and optional account as /inspect, plus the selected slice_id. Omit query. The server fetches the page again and rejects stale or unknown IDs with not_found. Table rows use pipe-separated cells. The date is currently null.

## Testing

```bash
python -m pytest -q
```

To run the benchmark smoke check (Bash and Node.js 22+), with a configured public search key:

```bash
export PORT=8787
export ENGINE_CMD='python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"'
MODE=check QUERY="Python documentation list sorting" bash run-benchmark.sh
```

See the [benchmark guide](https://hack.produck.dev/flame/benchmark) for the full HTTP contract.

## Project layout

```text
app/
  main.py      Routes, deadlines and response size limits
  find.py      Search router and standalone entry point
  discovery.py Benchmark and public search providers
  ranking.py   Search result scoring and deduplication
  responses.py Shared deadlines, limits and error handling
  schemas.py   Request and response models
  access.py    Guarded HTTP fetching and authorised sessions
  render.py    Playwright rendering
  evidence.py  Open a selected section, table or chart by slice ID
  outline.py   Parsing, slicing, ranking and warnings
tests/         Offline tests and fixtures
```

## Limitations

- PDF files aren't supported yet.
- Login and injection detection are heuristic.
- Token counts are estimates (about four characters per token).
- Authenticated access has only been tested with mocks.
- Pages that depend on third-party scripts may render incompletely.

## Team

- **Mrinmoy Chakraborty**: backend, integration and `/inspect`
- **Shritama Raha**: `/find` and evaluation
- **Jeet Routh**: `/open` and safety

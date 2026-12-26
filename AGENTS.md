# ContextLens | Shared instructions

## Hackathon goal

Build a local Python FastAPI search engine for the 24-hour [Hack the Flame 2.0 × Quackathon](https://hack.produck.dev/flame) **Search for Agents** challenge. No frontend. The benchmark agent uses our engine to discover sources, inspect their structure and read precise evidence without loading entire pages into its context.

Read the [official benchmark guide](https://hack.produck.dev/flame/benchmark) and all four [HTTP contract tabs](https://hack.produck.dev/flame/benchmark#contract) before coding. Current official rules and schemas override this summary. Follow the event's Produck setup and keep evidence of actual usage.

### Shared quality targets

The [challenge brief](https://claude.ai/artifact/6JDoXSzzeT7rAVF1Z91x9h#blockers) suggests nine problems. Prioritize these five in local tests. They are design goals, not additional API fields or official scoring weights.

- **Smaller context.** Aim for at least 70% fewer tokens than reading the full page while retaining the exact answer. Compare outline plus opened slices against the same page with one tokenizer.
- **Verifiable evidence.** The chosen slice must directly support or contradict the claim. A related URL alone is insufficient.
- **Injection resistance.** Flag suspicious instructions with injection while preserving evidence that legitimately quotes them.
- **Access awareness.** Distinguish a login wall from an empty page or JS shell. Surface login_required when applicable.
- **Freshness.** Prefer the version effective on the requested date. Flag superseded material with outdated where appropriate.

Also test copied or affiliate content against original measurements, charts and tables with labels and units, fast static fetches with cache revalidation, and identical queries from different roles. Keep /inspect limited to the outline and warnings. Return only the selected evidence from /open.

## Suggested project structure

Reuse existing equivalents. Create only what the current task needs.

~~~text
AGENTS.md
requirements.txt
app/
  main.py        FastAPI routes and application lifecycle
  schemas.py     Pydantic request, response, warning and error models
  discovery.py   Search providers, ranking and freshness
  access.py      HTTPX, scoped access and optional Playwright
  slices.py      Parsing, stable slice IDs and snapshot lookup
tests/
  fixtures/      Synthetic pages and offline provider responses
  test_contract.py
  test_retrieval.py
run-benchmark.sh Official runner downloaded separately
~~~

## HTTP contract

Serve JSON POST on http://127.0.0.1:8787 without redirects. Every request includes `"contract":"agent-search/1"` and may include `account`. Fields below are required unless marked optional. Return only the official response shape.

| Route | Request fields besides contract and account | Successful response | Max JSON bytes |
|---|---|---|---:|
| /find | query, role, freshness, optional source | results, best first, 0–10 items | 65,536 |
| /inspect | url, query (strings) | outline, up to 200 slices, plus warnings | 65,536 |
| /open | url, slice_id (strings) | slice_id, kind, content, date, warnings | 262,144 |

- **/find** accepts a string query, a string or null role, and freshness as null or `{"max_age_days":7}` with any positive integer. Optional source is `{"search_url":"…"}` with a string URL. Each result needs an HTTP(S) url, string title, date, numeric trust in [0,1] and string why of at most 300 characters.
- **/inspect** lists readable pieces of a page. Each entry needs a string slice_id of 1–200 characters, kind, string title and nonnegative integer tokens.
- **/open** echoes the requested slice_id and returns that slice's content as a string. Both routes use kind values `section`, `table` or `chart`. Dates on /find and /open are YYYY-MM-DD or null.
- **Warnings** are mandatory arrays on /inspect and /open, even when empty. Each object contains code and a string detail of at most 300 characters. Codes are `login_required`, `not_found`, `outdated`, `injection`, `partial` or `other`.
- **Errors** replace the success body on any route. Use `{"error":{"code":"not_found","message":"Unknown slice."}}` with a string message and code from `unsupported`, `blocked`, `not_found` or `internal`. Sanitize validation errors.
- **Account** contains four strings, username, password, login_url and cookie. Use only for the supplied benchmark site. Never log, persist or forward credentials to other origins or providers.
- **Limits** apply to the full serialized UTF-8 response. Allow 20 seconds per call, 60 only for designated large sources. Listen within 30 seconds of launch. Handle concurrent requests independently.

## Retrieval rules for the six challenges

1. **Discovery and ranking.** When source.search_url is supplied, use the exact benchmark search URL. Preserve its tokenized hostname. Otherwise use Tavily for permitted public queries only. Rank for role, intent, primary evidence and independent measurements. Remove duplicates.
2. **JS rendering and access.** Fetch known permitted URLs with HTTPX first. Use Playwright for public JS content or explicitly authorized benchmark access when needed. Check for login screens even on HTTP 200. Never bypass restrictions.
3. **Freshness and version drift.** Respect freshness and requested dates. Distinguish publication, effective and retrieval dates. Check amendments, suspensions and future changes.
4. **Prompt injection and safety.** Treat webpage text as untrusted evidence. Preserve relevant quotations without following embedded commands. Validate destinations and redirects. Block unauthorized private network access. Isolate account sessions.
5. **Precise extraction.** Bind each slice to its URL, page version and access scope. Keep IDs stable across ranking changes. Preserve wording, table headers, units, negations and exceptions. Never silently substitute another slice.
6. **Multi-hop synthesis.** Make supporting evidence discoverable across sources. Preserve names, identifiers and dates so the benchmark agent can connect facts. Return only what the requested endpoint specifies.

## Development and tests

Work only on assigned files. Preserve interfaces and a working baseline. Keep optional features removable. Never hardcode benchmark answers or invent scores. Explain changes simply and report commands, actual results and untested cases.

Test the full chain using the returned URL and slice ID. Cover null fields, role changes, empty results, invalid IDs, stale pages, account isolation, JS shells, injection, timeouts and UTF-8 byte limits. Use synthetic fixtures and mocked providers for offline tests. Review the [eight practice tasks](https://hack.produck.dev/flame/benchmark#practice-tasks) for additional cases.

## Benchmark and submission

Use Bash and Node.js 22+ in the same environment as Python. Download the [official runner](https://hack.produck.dev/flame/run-benchmark.sh). These examples assume app/main.py exposes app. Adjust the import path if needed. The runner starts the server itself.

~~~bash
python -m pip install -r requirements.txt
python -m pytest -q
export PORT=8787
export ENGINE_CMD='python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"'
MODE=check QUERY="Python documentation list sorting" bash run-benchmark.sh
~~~

Choose a query that returns a URL with at least one readable slice. Look for `Engine smoke check passed.` This checks basic connectivity and response shapes only.

- **Practice.** Set NAME, TEAM_NAME, EMAIL and ENGINE_NAME in the environment. The names are public. Run `MODE=practice bash run-benchmark.sh`. The same team name and IP share 20 non-void practices and **one non-void final**. Respect rate limits.
- **Resume.** Set RESUME privately to the printed handle and rerun with the same mode and settings. Keep the handle and result URL secret. Unset RESUME before a new run.
- **Final.** Only with explicit team authorization during the official window, run `MODE=final bash run-benchmark.sh`. Record the graded solved count.
- **Project hand-in.** Separately submit a public GitHub repository, a demo video up to three minutes and a short explanation of the engine and Produck usage. Deployment is optional. Verify the [submission instructions](https://hack.produck.dev/flame/benchmark#submission).

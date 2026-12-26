# ContextLens POST /find

## Setup on Windows

Use Python 3.11 or later. From the repository root, create the virtual environment only if it is missing.

```powershell
if (!(Test-Path .\.venv\Scripts\python.exe)) { py -3.11 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

For public search, put `TAVILY_API_KEY` in the root `.env` or supply it through the server process environment. A nonempty environment value takes precedence. Keep the key out of Git and logs. The HTTPX client needs direct outbound HTTPS to `api.tavily.com` and does not inherit proxy settings.

Start the shared app, which already mounts the search router.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8787
```

For search alone substitute `app.find:app`. Run one server per port. Set optional flags in the server process environment before startup. Only the Tavily key has a direct `.env` fallback.

| Setting | Default | Effect |
|---|---|---|
| `FIND_REWRITE` | `1` | Set to `0`, `false`, `off` or `no` to disable focused queries and follow-ups. Transient retries remain available. |
| `FIND_DIAGNOSTICS` | Off | `1` enables INFO events on `uvicorn.error.find` for timings, counts, depth, reported credits and error categories. Keep raw query traces and signed URLs private. |
| `FIND_WEIGHTS` | `{}` | JSON overrides for finite numeric coefficients in `app/ranking.py` DEFAULTS, e.g. `{"role":0.3}`. Unknown keys are invalid. |

## Request and response

```json
{"contract":"agent-search/1","query":"Orchard annual report 2023","role":null,"freshness":null}
```

Send `role` as free text or null and `freshness` as null or `{"max_age_days":7}` with a positive integer. Omit unused `source` and `account` objects. Blank queries return an empty results array.

Success returns `results` with zero to ten entries, best first, within 65,536 UTF-8 bytes. Each has an HTTP(S) `url`, `title`, ISO `date` or null, `trust` from 0 to 1 and `why` of at most 300 characters. The final explanation uses matching terms and available evidence, preferring a snippet over a title. If formatting would exceed the byte cap, the original ranked explanations remain. Trust is a heuristic, not a probability.

## Retrieval and ranking

- Public requests use Tavily REST. Basic depth is the default. A freshness limit selects advanced depth for the initial search. Length and quotes alone do not change depth.
- With rewriting enabled, release-note and linked historical questions can start with focused terms. Annual-report questions retain the original first query. Missing primary evidence, role-specific gaps or an uncovered question part can trigger one basic follow-up. Results merge and rank against the original question.
- At most two Tavily attempts share the budget. One transient retry, including eligible rate limits, consumes the follow-up slot. The public path budgets 18 seconds and skips a follow-up with less than two seconds left. The shared request wrapper uses a 19-second timeout. A failed follow-up preserves first results. Initial failure can return a controlled error.
- Ranking combines provider relevance, term and phrase matches, source and document clues, reporting period, version, language, role and freshness. It considers measurement evidence, promotional text and cross-site snippet overlap. URL and same-site duplicate checks can remove copies. Cross-site similarity alone only adjusts scores. Selected multi-part questions can promote complementary evidence.
- A maximum age requires a usable publication date. Without it, undated pages can remain. Date cutoffs, effective periods and supersession are inferred from available metadata and text. A filing date alone does not prove the reporting year.

## Scoped search and integration

With `source.search_url`, send the supplied allowed HTTPS benchmark URL unchanged, including signed parameters and tokenized hostname. The guarded client fetches it directly without appending a query, rewriting or calling Tavily. It resolves relative links and accepts same-origin results from static HTML, JSON arrays or a JSON `results` list. A matching login origin permits an existing account cookie. Public requests with account data are blocked. Discovery does not perform password login or render JavaScript.

Keep the shared schemas, error wrapper and guarded access client in place. Pass selected URLs unchanged to downstream inspection with the appropriate account scope. Verify source text and dates through inspection before relying on them. Snippets cannot prove authorship or recover missing pages.

Private `app.discovery.usage` counters are per process. Reported credits, estimates when absent and unknown failure costs must be distinguished. Reconcile actual usage with provider billing. See [SEARCH_REPORT.md](SEARCH_REPORT.md) for coverage gaps and coordinated live checks.

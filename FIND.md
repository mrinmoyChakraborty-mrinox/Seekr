# ContextLens POST /find

`/find` returns ranked source links and short evidence for downstream inspection. It searches either the public web or the benchmark site supplied in the request.

## Setup

Use Python 3.11 or newer. From the repository root in PowerShell, reuse the project environment if present.

```powershell
if (!(Test-Path .\.venv\Scripts\python.exe)) { py -3.11 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

For public searches, set `TAVILY_API_KEY` in the server environment or in the project-root `.env` file. A nonempty process value takes precedence. Keep credentials out of source control and logs. The HTTPX client needs direct HTTPS access to `api.tavily.com` and ignores proxy environment variables.

Start the shared app, which already includes the search router.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8787
```

For search alone, substitute `app.find:app`. Use only one server on the port.

### Settings

Set these in the server process environment before startup. Only the Tavily key has a direct `.env` fallback in discovery.

| Variable | Default | Behaviour |
|---|---|---|
| `FIND_REWRITE` | `1` | Set to `0`, `false`, `off` or `no` to disable focused queries and follow-ups. Transient retries remain available. |
| `FIND_DIAGNOSTICS` | Off | `1` enables INFO events on `uvicorn.error.find` for timings, counts, depth, reported credits and error categories. Keep detailed traces and signed URLs private. |
| `FIND_WEIGHTS` | `{}` | Override finite numeric weights from `app/ranking.py` DEFAULTS, for example `{"role":0.12,"exact":0.10}`. Unknown keys are invalid. |

## Contract

Send JSON to `POST http://127.0.0.1:8787/find`. For example,

```json
{
  "contract": "agent-search/1",
  "query": "What are the runtime limits for this service?",
  "role": "software engineer",
  "freshness": null
}
```

Include `role` as free text or null and `freshness` as null or an object such as `{"max_age_days":30}` with a positive integer. Omit unused `source` and `account` objects. Blank queries return an empty results array.

A successful response contains `results` with up to ten entries, best first, within 65,536 UTF-8 bytes. Each entry has an HTTP(S) `url`, `title`, ISO `date` or null, numeric `trust` in [0, 1] and `why` of at most 300 characters. Trust is a normalized ranking score. Legal source priority and complementary evidence can change display order, so clients should preserve the returned order.

## Public search

1. Normalize whitespace outside quoted phrases. Choose depth from the original question. Basic is the default. Freshness limits and recognized financial, legal, multi-part or software-release questions can select advanced depth. Length alone does not trigger it.
2. Search Tavily over REST. With rewriting enabled, some questions start with focused search terms. Rank against the original question, check for a suitable primary source and identify missing evidence.
3. Use at most **two Tavily attempts per request**. A transient first-call failure or eligible rate limit can consume the second attempt as a retry. Otherwise a basic follow-up can seek a primary source, role-specific evidence or another part of the question. Merge and rerank against the original question. A failed or empty follow-up leaves the first results available.

The public search budget is 18 seconds. Each initial attempt has an eight-second outer limit, subject to remaining time. A follow-up needs at least two seconds left. The shared request wrapper times out after 19 seconds. Failure without usable first results can produce a controlled error.

### How results are chosen

- **Relevance and roles.** Ranking uses query terms, phrases, provider relevance and source evidence. Free-text roles match titles, URL paths and snippets. Finance, engineering, security and business profiles add related vocabulary. Other roles can supply meaningful terms for a second search. A qualifying primary source that already suits the role can suppress it. A null role adds no role signal.
- **Freshness.** A maximum age requires a usable publication date. Otherwise undated pages can remain. Explicit historical applicability questions use date cutoffs and available effective or expiry information. A financial reporting date can identify the requested period even when the filing was published later.
- **Multi-hop questions.** For supported relationships and birth questions, discovery looks for one confidently linked person and can search for that person's biography. Ambiguous or missing names stop this follow-up. Coverage can promote complementary evidence near the top. Annual-report queries bypass multi-hop diversification.
- **Legal questions.** Focused searches retain recognized case names and citations and seek full opinions. Matching citation paths, citations in titles and explicit opinion labels receive priority over commentary. A citation quoted in a snippet alone is weaker evidence.
- **Software releases.** Searches can target official release histories, announcements or notes. Ranking considers the requested branch, version, LTS and cutoff, differentiates initial `x.y.0` releases from patches and discounts previews and release candidates. First-party release records receive scoring credit. Release coverage preserves the score leader and can promote another requested series within the same source-quality tier.
- **Originality.** Methodology and measurement evidence can improve rank. Promotional language and near-identical cross-site snippets can reduce scores. URL and same-site duplicate checks remove copies. Cross-site similarity alone does not delete a result.

## Scoped search and limitations

With `source.search_url`, discovery requests the supplied allowed HTTPS benchmark URL directly, preserving its query string. It never sends the scoped request or account to Tavily. It parses static HTML, JSON arrays and JSON `results` lists, resolving relative links on the same origin. A matching login origin permits an existing cookie. Discovery does not perform password login or render JavaScript. Account-bearing requests without a source are blocked.

Pass selected URLs and the appropriate account scope to `/inspect` and `/open`. Confirm the underlying text, date and source there. Snippets can omit names, release dates and document context. Publisher matching, legal classification and version detection are heuristic. A retry can leave no opportunity for a missing second source.

Private `app.discovery.usage` counters are process-local. Separate reported credits from estimates and unknown failure costs. Check provider billing for actual totals. See [SEARCH_REPORT.md](SEARCH_REPORT.md) for recorded results and unresolved cases.

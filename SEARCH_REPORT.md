# Search report -> POST /find

The merged app scored **7/55, then 8/55** in practice. The later fixes have not been benchmarked. The reported practice scores therefore cannot establish their impact.

## Recorded results

| Measure | Result | Scope |
|---|---|---|
| Last test run | 262 passed, 1 skipped | Before the release changes |
| Practice runs | 7/55 -> 8/55 | Merged code, before the later fixes |
| Live `/find` latency | 3.6–5.2 seconds | Three long queries on an earlier version. The range alone cannot establish a mean. |
| Tavily credits | Not measured | The two-attempt limit is per request. Total usage is unknown. |

These figures and the live observations below were supplied by the project team. No tests, live searches or benchmarks were run for this documentation update.

## Before and after

The middle column describes implementation changes. The final column records only reported live observations, which may predate the most recent edits.

| Example | Earlier behaviour -> change | Live observation |
|---|---|---|
| Mobile kitchen | Fixed role profiles missed other occupations -> free-text role follow-ups and stronger title and URL matching | Fitting pages ranked first for disaster relief and festival roles. The community role’s page ranked fifth. |
| Brown v. Board | Summaries could benefit from repeating case terms -> full-opinion searches and citation-aware source priority | Full-opinion pages appeared in the top five. |
| Go releases | Generic release retrieval -> focused history and announcement searches with version-aware ranking | Go release pages ranked first and second. |
| Ruby release series | Coverage could put a lower-scoring version page first -> preserve the score leader and reward first-party release records | The official page ranked second **before the latest fix**. Its position afterward is unverified. |

## Files and improvements

| File | Scope |
|---|---|
| `app/discovery.py` | Existing implementation changes cover adaptive depth, role-aware follow-ups, linked-name extraction, legal and release searches, timeouts and a retry sharing the second attempt with rewriting. |
| `app/ranking.py` | Existing changes cover reporting periods versus publication dates, historical applicability, role relevance, originality, opinion priority, stable versus preview releases and complementary evidence. |
| [FIND.md](FIND.md) | Updated setup, settings, request contract, routing, ranking and limitations. |
| `SEARCH_REPORT.md` | Recorded the supplied results, their timing and remaining verification needs. |

Only the two Markdown files changed during this documentation pass.

## Unresolved cases and integration

| Case | Status and next check |
|---|---|
| Hubble biography | Biography not retrieved. Check whether a retry consumed the follow-up slot and whether the first results identify one person confidently. |
| Python release notes | Notes not found. Review both provider result sets before attributing this to ranking. |
| Microsoft annual report | Weak results still follow the annual report. Inspect the remaining candidates for original filings and duplicate copies. |
| Boeing reporting date | The date fix has not been checked live. Verify that a filing published after the reporting period remains eligible. |
| Benchmark `source.search_url` | Tested offline only. Verify a real scoped request, relative links and the handoff to inspection with the correct account scope. |

For the next coordinated run, use the shared app and settings in [FIND.md](FIND.md). Check the release changes against the full suite, repeat the live examples on the same build, and record request timing and provider credits. Keep the next merged practice result separate from the earlier runs.

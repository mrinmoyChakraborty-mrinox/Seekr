# Search report for POST /find

Branch `feature/search-improvements`. This documentation pass updated [FIND.md](FIND.md) and created [SEARCH_REPORT.md](SEARCH_REPORT.md). No code or tests changed. The implementation reviewed is in `app/find.py` (router), `app/discovery.py` (retrieval and explanations) and `app/ranking.py` (scoring and selection).

## Results and evidence

The latest user-reported suite run had **136 passed and 1 skipped**. No tests were run for this report. The following live observations came from the user.

| Role on the same query | Before | After |
|---|---|---|
| Finance manager | Same order as the other roles | No separate post-change ranking supplied |
| Software engineer | Same order as the other roles | Limits pages ranked first |
| Security officer | Same order as the other roles | Security pages occupied ranks 2–5 |

Three long queries took 3.6 s, 4.3 s and 5.2 s before later changes. Their arithmetic mean was **4.37 s** (13.1 s divided by 3). This small sample does not establish current latency or worst-case performance.

**Total Tavily credits used during testing were not measured.** The code allows at most two public attempts, sharing the second slot between a retry and a follow-up. Process counters distinguish provider-reported usage from estimates. Attempt limits cannot establish historical billing.

## What the implementation does

- Combines source-name and topic matches with document type, investor or documentation context, requested reporting year, language and version clues. It distinguishes publication dates from reporting periods and applies freshness and effective-date checks.
- Uses role terms during scoring and can search for missing role evidence. Selected multi-part questions use focused retrieval and complementary source selection. Annual-report questions bypass multi-hop coverage.
- Merges recognized tracking variants and filters same-site duplicates. It rewards evidence of measurements and methods, discounts advertising and reduces scores for weaker cross-site snippet matches without removing independent URLs solely for similar text.
- Formats the final `why` from available evidence after search decisions. No additional response fields are required.

## Section 14 coverage

Static review of existing test definitions. **Direct** means the expected behavior has an assertion, **partial** means a related case exists, and **missing** means no matching test was identified. These labels do not report individual execution results.

| Case | Coverage | Existing evidence or gap |
|---|---|---|
| Financial report vs blog | Partial | `test_investor_page` compares an investor report with a library copy. No explicit competing blog. |
| Legal opinion vs commentary | Missing | No judgment-versus-commentary ranking case found. |
| Outdated vs current policy | Direct | `test_comparison` includes superseded and effective policy candidates. |
| Historical query | Direct | `test_dates` selects the policy available at an as-of date. |
| Future regulation | Partial | `test_dates` excludes a later publication. No explicit already-published regulation with a future effective date. |
| Different roles | Direct | `test_same_input` changes role for the same candidates. |
| Duplicate search results | Direct | `test_duplicates` covers tracking and fragments. `test_near_duplicates` covers similar content. |
| Affiliate vs measurement | Direct | `test_comparison` includes affiliate and measured-latency candidates. `test_independent_measurements` covers benchmarking. |
| Multi-hop question | Missing | No assertion that distinct sources cover both parts of a question. |
| Null role | Direct | `test_comparison` includes role-free ranking cases. |
| Null freshness | Direct | `test_depth` and `test_long_query_and_drops` use the normal null-freshness request. |
| Empty results | Direct | `test_empty_twice_stops` and `test_duplicates` cover empty results. |
| Provider timeout | Direct | `tests/test_find_http.py` exercises timeout handling. `test_retry_once_no_third_rewrite` covers retry recovery. |
| Invalid URLs | Direct | `test_long_query_and_drops` mixes valid URLs with unsafe schemes, credentials and malformed ports. |
| Benchmark HTML search | Direct | `test_source_contract` checks HTML extraction and relative links offline. |
| Benchmark JSON search | Direct | `test_source_contract` covers a results object and a top-level array offline. |
| Account-based requests | Direct | `test_source_contract` checks cookie routing, no external call and log redaction. `test_private_routing` covers isolation. |
| Long query | Direct | `test_long_query_and_drops` checks the query sent to mocked Tavily and the returned result. |
| Oversized response | Direct | `test_limits` and `test_utf8_response_bytes` check serialized byte limits. |

## Remaining limitations and integration

Python release notes are still missing. For Microsoft FY2023 the annual report ranks first, followed by weak results. The observations do not isolate retrieval from ranking as the cause. Similar snippets cannot establish which publisher originated a claim.

Benchmark `search_url` has only offline fixture coverage. The user has not run `MODE=check`. No live benchmark result is claimed.

For integration, use the shared app and environment described in [FIND.md](FIND.md). Confirm public provider access and capture timing and billing for the current build. Coordinate a real scoped URL and any required matching session with the team, verify handoff to `/inspect` and `/open`, then run the shared smoke check and `MODE=check` together before practice.


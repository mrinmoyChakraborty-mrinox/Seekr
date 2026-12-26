Shritama, our current benchmark score is 4/55. Search quality is one of the most important areas because every subsequent operation depends on finding the correct source.

Even if /inspect and /open work perfectly, we cannot answer a question if /find returns irrelevant sources.

These benchmark categories are particularly affected by your work.
Category	Current score
Evidence verification	0/9
Freshness	0/6
Spam detection	0/1
Role-based search	0/4
Multi-hop research	0/9
Charts and tables	0/8
1. Files you own
- app/discovery.py
- app/ranking.py
- app/find.py
- Relevant search and ranking tests.
- FIND.md documentation.
Do not modify main.py, schemas.py, outline.py, access.py or evidence.py without coordinating with me.

Read AGENTS.md and the official benchmark documentation before starting.

https://hack.produck.dev/flame/benchmark/
2. First verify that search actually works
Before adding more ranking algorithms, verify the existing implementation end to end.

Check whether:
- Tavily API calls are succeeding.
- The API key is correctly loaded.
- Tavily credits are available.
- Long queries are accepted.
- Search results contain usable URLs.
- Provider exceptions are being handled correctly.
- Benchmark-provided search URLs return results.
- Ranking is accidentally removing useful results.
- Requests are completing within the benchmark timeout.
- Results are being rejected during schema validation.
Add safe diagnostic logging during development.

Record information such as:
Provider request duration
Number of raw results
Number of valid results
Number of duplicate results removed
Number of final results
Ranking duration
Provider error category

Never log passwords, cookies, API keys, private benchmark URLs, account information or sensitive queries.
3. Improve query understanding
The benchmark contains long and complicated natural-language questions.

Sending every question directly to Tavily may produce generic articles instead of the actual source.

Implement general-purpose query understanding and optional query refinement.
Identify
- Organizations and company names.
- People and entities.
- Financial metrics.
- Specific years and dates.
- Legal case names.
- Legal citations.
- Document types.
- Version numbers.
- Comparisons.
- Requested units.
- Official documentation requirements.
Example
Original query:
According to Example Corporation's annual report for
2023, what was the total inventory reported on its
consolidated balance sheet?

A useful refined query could be:
Example Corporation 2023 annual report
consolidated balance sheet inventory

Another example:
Does Smith v Jones, 123 F.3d 456 support the
following legal claim?

A useful refined query could be:
"Smith v Jones" "123 F.3d 456" opinion

Important rules
- Preserve important names.
- Preserve dates and years.
- Preserve legal citations.
- Preserve version numbers.
- Preserve negations.
- Preserve the original search intent.
- Do not hardcode individual benchmark questions or answers.
- Avoid unnecessary API calls.
- Use additional searches selectively when initial results are weak.
- Keep the entire request within the benchmark time budget.
4. Improve primary-source ranking — Highest priority
Our search engine needs to prefer sources containing original, verifiable evidence.
Financial questions
Prefer:
1. Original regulatory filings.
2. Official annual reports.
3. Company investor relations documents.
4. Original financial statements.
5. Reliable financial databases.
6. Secondary articles.
Penalize:
- Generic finance blogs.
- Stock prediction pages.
- SEO-generated summaries.
- Unrelated market news.
- Pages discussing the wrong financial year.
Legal questions
Prefer:
1. Original court opinions.
2. Official judicial records.
3. Reliable legal databases containing full judgments.
4. Complete case text.
5. Legal commentary only when necessary.
The benchmark may require an exact sentence from a judgment. A blog explaining the judgment is usually insufficient.
Software and technology questions
Prefer:
1. Official release announcements.
2. Official release notes.
3. Official documentation.
4. Original project repositories.
5. Technical articles.
Distinguish between:
- Stable releases.
- Alpha releases.
- Beta releases.
- Release candidates.
- Patch releases.
- Major and minor releases.
Statistical questions
Prefer:
- Official census records.
- Government datasets.
- Original statistical tables.
- Official tournament results.
- Original research publications.
Implement these using general-purpose intent and source-quality signals. Do not create benchmark-specific answer mappings or rules for individual test sites.
5. Improve ranking algorithm
Review the existing ranking implementation before replacing anything.

The scoring system should consider:
Ranking factor	Suggested starting weight
Query relevance	30%
Primary-source quality	20%
Direct evidence availability	15%
Date and version relevance	15%
Role relevance	10%
Source originality	10%
These are proposed starting weights for testing, not official benchmark scoring weights.

Apply additional penalties where appropriate for:
- Duplicate content.
- Incorrect years.
- Unrelated entities.
- Affiliate content.
- Misleading titles.
- Keyword stuffing.
- Outdated versions.
- Irrelevant document types.
Avoid relying exclusively on Tavily's original relevance score.

Use the result title, URL, snippet, available dates and other reliable metadata.

Keep the ranking deterministic so that identical requests produce consistent results where the underlying provider results are unchanged.
6. Implement proper freshness handling
We scored 0/6 in freshness.

The search engine must understand the difference between:
- Recently published information.
- Historically correct information.
- Currently effective information.
- Future changes.
- Superseded versions.
- Amended or suspended rules.
Example
Suppose a user asks:
What was the applicable regulation on 15 December 2025?

Available sources:
Source	Status
Regulation A	Effective January 2024
Regulation B	Effective June 2025
Regulation C	Effective January 2026
The search engine should prioritize Regulation B if it was applicable on the requested date.

Regulation C is newer but was not yet effective.
Requirements
- Detect dates explicitly mentioned in queries.
- Respect freshness.max_age_days.
- Prefer the relevant historical version for historical questions.
- Penalize superseded information when searching for current rules.
- Recognize amendment, repeal and suspension terminology.
- Avoid treating every old document as irrelevant.
- Do not confuse retrieval dates with publication dates.
- Return null when reliable dates are unavailable.
For a historical financial question, an original annual report from the specified year may be the best possible result.
7. Implement meaningful role-based ranking
We scored 0/4 in role-based search.

The benchmark may send identical queries with different roles.

For example:
Query: Cloud hosting paid plan

Role	Preferred evidence
Finance manager	Pricing, billing, included usage
Software engineer	CPU limits, memory, runtime limits
Security officer	Isolation, vulnerabilities, security architecture
Business owner	Costs, scalability, business features
Implement a generalized role-understanding mechanism.

Consider:
- Role descriptions.
- Relevant concepts.
- Document titles.
- Search snippets.
- Evidence types.
- Professional terminology.
The result ordering should change when the role changes and appropriate sources are available.

Do not simply append the role to the search query and assume the problem is solved.

Role relevance must influence the final ranking.

When role=null, ranking should continue working normally.
8. Improve spam detection and originality
We scored 0/1 in this category.

Implement signals that distinguish original research from copied recommendations.
Positive signals
- Original measurements.
- Experimental methodology.
- Reproducible tests.
- Hardware and software configurations.
- Raw data.
- Benchmark results.
- Detailed comparisons.
- First-hand observations.
Negative signals
- Affiliate-heavy content.
- Repeated promotional phrases.
- Generic recommendations.
- Copied descriptions.
- Near-identical snippets across several websites.
- Unsupported claims.
- Excessive advertising language.
For example, if three blogs recommend the same product but one independent engineer has published actual performance measurements, the measurement-based source should receive a substantial ranking advantage for a performance-related question.

Implement lightweight similarity detection using normalized text, token overlap or another suitable method.

Avoid removing genuinely independent sources that happen to discuss the same subject.
9. Improve multi-hop search support
We scored 0/9 in multi-hop research.

These questions require gathering evidence from multiple sources.
Example
Who designed a particular landmark, when was that
person born, and how many years separate their
birth from another historical event?

The agent may need:
1. A source identifying the designer.
2. A reliable biography containing the designer's birth year.
3. A source confirming the historical event date.
Your job is to make these sources discoverable.
Requirements
- Preserve important entities in search queries.
- Avoid returning ten near-identical results.
- Maintain diversity across useful evidence types.
- Recognize queries containing multiple information needs.
- Support subsequent searches using newly discovered names.
- Prefer authoritative biographical and historical records.
- Avoid excessive diversification when a single primary source is clearly best.
Do not attempt to generate the final answer inside /find. The benchmark agent handles reasoning and synthesis.
10. Verify benchmark-provided search URLs
This is extremely important.

When the request contains:
{
  "source": {
    "search_url": "https://provided-search-url"
  }
}

The engine must use the exact provided search URL.
Requirements
- Preserve the complete tokenized hostname.
- Preserve all existing query parameters.
- Do not append extra search parameters.
- Do not replace the provided search URL with Tavily.
- Do not send private benchmark queries to external providers.
- Support authorized account access through the existing access layer.
- Parse supported HTML and JSON search results.
- Resolve relative URLs correctly.
- Preserve descriptions and available dates.
- Avoid accidentally filtering valid results.
- Respect the existing network security and account-isolation rules.
If benchmark search result parsing is broken, several categories could fail simultaneously.

Test this independently using synthetic fixtures.
11. Improve performance and reliability
The normal benchmark request budget is 20 seconds.

Aim to complete /find comfortably within that limit.

Implement or verify:
- Explicit provider timeouts.
- Controlled retries for transient failures.
- Proper handling of rate limits.
- Efficient ranking.
- Bounded search expansion.
- Duplicate removal.
- Independent concurrent request handling.
- Safe error responses.
- Tavily credit usage tracking.
Avoid making several sequential 15-second searches.

Do not introduce unnecessary paid APIs, large local language models or additional infrastructure.
12. Improve the why field
Every result should clearly explain why it was selected.

Avoid generic explanations such as:
Relevant result for your query.

Prefer evidence-based explanations such as:
Official annual report matching the requested
financial year and containing consolidated
financial statements.

Or:
Independent performance comparison containing
original measurements and testing methodology.

Only describe evidence supported by the available result information.

Do not fabricate source characteristics.

Keep why within 300 characters.
13. Preserve the official API contract
Do not change the existing /find interface.
async def find(req: FindRequest) -> FindResponse:

The response must remain:
{
  "results": [
    {
      "url": "https://example.com/document",
      "title": "Official document",
      "date": "2025-01-01",
      "trust": 0.95,
      "why": "Original publication matching the query."
    }
  ]
}

Requirements:
- Maximum 10 results.
- Best result first.
- Trust between 0 and 1.
- Valid HTTP or HTTPS URLs.
- Valid ISO dates or null.
- Maximum 300 characters for why.
- Entire serialized response within 65,536 bytes.
- No extra unofficial fields.
14. Tests you must implement
Test	Expected behaviour
Financial report vs blog	Original report ranks higher
Legal opinion vs commentary	Original judgment ranks higher
Outdated vs current policy	Correct effective version ranks higher
Historical query	Correct historical document preferred
Future regulation	Future version penalized when inapplicable
Different roles	Appropriate result ordering changes
Duplicate search results	Duplicates removed
Affiliate vs measurement	Original measurements preferred
Multi-hop question	Diverse supporting sources available
Null role	Normal ranking works
Null freshness	Normal ranking works
Empty results	Valid empty array
Provider timeout	Controlled error
Invalid URLs	Invalid results rejected
Benchmark HTML search	Correct results parsed
Benchmark JSON search	Correct results parsed
Account-based requests	Credentials isolated
Long query	Search remains functional
Oversized response	Byte limits respected
Use mocked Tavily responses and synthetic benchmark fixtures wherever possible to avoid wasting API credits.

Run:
python -m pytest -q

15. Completion requirements
Before submitting your work, send me:
- Files changed.
- Ranking improvements implemented.
- Before-and-after ranking examples.
- Test results.
- Average search response time based on actual measurements.
- Tavily API usage during testing.
- Remaining limitations.
- Any integration requirements from my side.
Work on a separate branch.
git switch -c feature/search-improvements

Do not run the official practice or final benchmark independently.

Priority order
1. Verify existing search functionality.
2. Verify benchmark-provided search URL parsing.
3. Primary-source ranking.
4. Query understanding.
5. Freshness and historical relevance.
6. Role-based ranking.
7. Multi-hop support.
8. Spam and duplicate detection.
9. Performance and testing.
Common instructions to send both of them
We are working on the same backend, so please stay within your assigned files. Do not change the shared schemas, endpoint contracts or other people's implementations without coordination.

Our current baseline is 4/55. The objective is to improve actual retrieval quality and benchmark performance. Passing unit tests alone is insufficient.

Read AGENTS.md and the official benchmark documentation before coding. Test with realistic examples, preserve the existing working functionality, and avoid hardcoding benchmark-specific answers.

Make incremental commits, report actual test results, and communicate blockers immediately. Do not push directly to main or run the official final benchmark.

Once everyone has finished, we will integrate the branches, run the complete test suite, perform a smoke check and then run another practice benchmark together.
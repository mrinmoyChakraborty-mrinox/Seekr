from types import SimpleNamespace as R

from app.filings import filing_order

SEC = "https://www.sec.gov/Archives/edgar/data/1/000/abc-20230930.htm"
ROWS = [R(url="https://study.example/abc-10-k", title="ABC 10-K"),
        R(url="https://abc.example/FY-2023-Q1/balance-sheets", title="Balance sheets"),
        R(url=SEC, title="abc-20230930")]


def test_official_filing_first_and_quarterly_last():
    out = filing_order("ABC FY2023 Form 10-K balance sheet as of September 30, 2023", ROWS)
    assert [str(r.url) for r in out] == [SEC, ROWS[0].url, ROWS[1].url]


def test_other_questions_are_untouched():
    assert filing_order("python type aliases", ROWS) is ROWS
    assert filing_order("ABC Q1 quarterly report and annual report", ROWS) is ROWS


def test_wrong_year_filing_is_not_promoted():
    rows = [R(url="https://abc.example/report", title="ABC annual report"),
            R(url="https://www.sec.gov/Archives/edgar/data/1/000/abc-20260131.htm", title="")]
    out = filing_order("ABC FY2019 Form 10-K as of February 2, 2019", rows)
    assert str(out[0].url) == rows[0].url


def test_public_find_applies_the_order(monkeypatch):
    import asyncio

    from app import discovery
    from app.schemas import FindRequest, FindResponse

    def result(url):
        return {"url": url, "title": "ABC 10-K", "date": None, "trust": 0.5, "why": "x"}

    quarter = "https://www.sec.gov/Archives/edgar/data/1/000/abc-20231230.htm"

    async def fake(req, **kwargs):
        rows = [result(quarter), result("https://study.example/abc"), result(SEC)]
        return FindResponse(results=rows)

    monkeypatch.setattr(discovery, "_find", fake)
    req = FindRequest(contract="agent-search/1", role=None, freshness=None,
                      query="ABC FY2023 Form 10-K as of September 30, 2023")
    urls = [str(r.url) for r in asyncio.run(discovery.find(req)).results]
    assert urls[0] == SEC and urls[-1] == quarter

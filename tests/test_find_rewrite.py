"""Offline C09 call counts and contract regression tests."""
import asyncio
from unittest.mock import patch

import pytest

from app import discovery as d
from app.schemas import FindRequest, Failure

QUERY = "Lunara storage fees"
BLOG = dict(url="https://magazine.test/a", title=QUERY, score=.8)
NAME_ONLY = dict(url="https://lunara.test/fees", title=QUERY, score=.8)


def run(query=QUERY, **kwargs):
    return asyncio.run(d.find(FindRequest(contract="agent-search/1", query=query,
                                        role="developer", freshness=None, **kwargs)))


def reply(rows, credits=1):
    return {"results": rows, "usage": {"credits": credits}}


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setenv("FIND_REWRITE", "1")
    with patch.dict(d.usage, clear=True):
        yield


def test_rewrite_cost_sample():
    # Same four inputs as before: name-only, measurements, empty, secondary.
    samples = [[NAME_ONLY], [dict(BLOG, content="Measured fees and methodology")], [], [BLOG]]
    counts = []
    for rows in samples:
        with patch.object(d, "tavily_request", side_effect=[reply(rows), reply([NAME_ONLY])]) as mock:
            run()
            counts.append(mock.call_count)
    assert counts == [2, 2, 2, 2]
    assert d.usage["rewrite_requests"] == 4
    assert d.usage["reported_credits"] == 8


def test_preserve_original_terms_merge_and_rank():
    query = 'Lunara "One  Box" 2024 v2.7 API 42'
    duplicate = dict(BLOG, url=BLOG["url"] + "?utm_source=copy")
    with patch.object(d, "tavily_request", side_effect=[
        reply([BLOG], 2), reply([duplicate, NAME_ONLY])
    ]) as provider, patch.object(d, "rank", wraps=d.rank) as ranking:
        result = run(query)
    first, second = provider.call_args_list
    assert first.kwargs["query"] == query
    assert second.kwargs["query"] == query + " official documentation"
    assert second.kwargs["search_depth"] == "basic"
    assert all(call.args[1] == query for call in ranking.call_args_list)
    assert {str(row.url) for row in result.results} == {BLOG["url"], NAME_ONLY["url"]}
    assert len(result.results) == 2


def test_empty_twice_stops():
    with patch.object(d, "tavily_request", return_value=reply([])) as provider:
        assert not run().results
        assert provider.call_count == 2


@pytest.mark.parametrize("second", [TimeoutError(), RuntimeError(), reply([]), reply(None)])
def test_first_survives_failure(second):
    with patch.object(d, "tavily_request", side_effect=[reply([BLOG]), second]) as provider:
        assert run().results[0].title == QUERY
        assert provider.call_count == 2


def test_no_time_left():
    with patch.object(d, "monotonic", side_effect=[0, 0, 17]), patch.object(
        d, "tavily_request", return_value=reply([BLOG])
    ) as provider:
        assert run().results[0].title == QUERY
        provider.assert_called_once()


def test_disabled(monkeypatch):
    monkeypatch.setenv("FIND_REWRITE", "off")
    with patch.object(d, "tavily_request", return_value=reply([])) as provider:
        assert not run().results
        provider.assert_called_once()


def test_scoped_search_never_rewritten():
    account = dict(username="fixture", password="private", login_url="https://demo.test/login", cookie="sid=x")
    with patch.object(d, "tavily_request") as provider, patch.object(d, "site_search", return_value=[]):
        assert not run(source={"search_url":"https://demo.test/search"}, account=account).results
        with pytest.raises(Failure):
            run(account=account)
        provider.assert_not_called()


def test_matching_domain_alone_must_not_suppress_retry():
    query = "Rivermoor transit map"
    directory = dict(url="https://rivermoor.test/map", title=query, score=.95)
    trace = {}
    d.rank([directory], query, trace=trace)
    assert trace[0]["parts"]["authority"] > 0
    with patch.object(d, "tavily_request", side_effect=[reply([directory]), reply([])]) as provider:
        result = run(query)
    assert provider.call_count == 2
    assert result.results[0].title == query


def test_matching_domain_with_documentation_skips_retry():
    query = "Rivermoor API documentation"
    manual = dict(url="https://docs.rivermoor.test/api", title=query, score=.9)
    with patch.object(d, "tavily_request", return_value=reply([manual])) as provider:
        run(query)
    provider.assert_called_once()


@pytest.mark.parametrize("path,title", [
    ("pa/4.5", "Rivermoor API documentation 4.5"),
    ("fr/4.5", "Rivermoor API documentation 4.5"),
    ("2.1", "Rivermoor API documentation 2.1 archived"),
    ("dev", "Rivermoor API documentation 5.0rc1"),
])
def test_wrong_language_or_obsolete_cannot_skip(path, title):
    row = dict(url=f"https://docs.rivermoor.test/{path}", title=title, score=.99)
    with patch.object(d, "tavily_request", side_effect=[reply([row]), reply([])]) as mock:
        run("Rivermoor API documentation")
    assert mock.call_count == 2


def test_diagnose_translation_and_older_releases():
    rows = [dict(url=f"https://docs.rivermoor.test/{path}", title=f"Rivermoor API documentation {v}")
            for path, v in (("pa/5", "5.2"), ("2", "2.9"), ("3.1", "3.1"))]
    current = dict(url="https://docs.rivermoor.test/5", title="Rivermoor API documentation 5.2")
    req = FindRequest(contract="agent-search/1", query="Rivermoor API documentation",
                      role="developer", freshness=None)
    details = {}
    with patch.object(d, "tavily_request", side_effect=[reply(rows), reply([current])]):
        asyncio.run(d.find(req, diagnostic=details))
    assert details["primary"] is None
    assert details["second"] == [current["url"]]
    details = {}
    with patch.object(d, "tavily_request", return_value=reply([current])):
        asyncio.run(d.find(req, diagnostic=details))
    assert details["primary"][1] == current["url"]
    assert details["decision"] == "primary found"
    assert "second" not in details



def python_rows():
    # URLs from the diagnostic. Titles, snippets and provider scores are synthetic.
    return [
        dict(url="https://documentation.help/IronPython/sorting.html",
             title="IronPython sorting documentation", content="Python list sorting documentation", score=.98),
        dict(url="https://docs.python.org/pa/3/howto/sorting.html",
             title="Python 3.15 documentation", content="Sorting", score=.3),
        dict(url="https://docs.python.org/2/howto/sorting.html",
             title="Python 2.7 documentation", content="Python list sorting documentation", score=.9),
        dict(url="https://docs.python.org/3.14/howto/sorting.html",
             title="Python 3.14 documentation", content="Sorting", score=.4),
    ]


def test_current_local_manual_survives_translated_branch_and_mirror():
    rows = python_rows()
    trace = {}
    ranked = d.rank(rows, "Python list sorting documentation", "developer", trace=trace)
    assert ranked[0]["url"] == rows[3]["url"]
    assert not trace[3]["obsolete"]
    assert trace[2]["obsolete"]
    assert trace[0]["group"] == "unverified_version"


def test_map_dataset_is_not_research_intent():
    row = dict(url="https://kolkata-bus.vercel.app/metro", title="Kolkata metro route map",
               content="Dataset and methodology", score=.95)
    with patch.object(d, "tavily_request", return_value=reply([row])) as mock:
        run("Kolkata metro route map")
        assert mock.call_count == 2
        mock.reset_mock()
        run("Kolkata metro research methodology")
        mock.assert_called_once()

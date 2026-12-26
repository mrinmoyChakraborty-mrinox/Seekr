import asyncio
from unittest.mock import patch

import httpx
import pytest

from app import discovery as d
from app.schemas import Failure, FindRequest


REQUEST = FindRequest(contract="agent-search/1", query="Orchid fees", role=None, freshness=None)
ROW = {"url": "https://review.test/fees", "title": "Orchid fees"}


def status(code, delay=None):
    req = httpx.Request("POST", "https://provider.test/search")
    headers = {"Retry-After": delay} if delay else {}
    return httpx.HTTPStatusError("private", request=req,
                                 response=httpx.Response(code, headers=headers, request=req))


@pytest.mark.parametrize("error", [status(429, "2"), status(503), httpx.ReadTimeout("slow"),
                                    httpx.ConnectError("offline"), httpx.RemoteProtocolError("closed")])
def test_retry_once_no_third_rewrite(error):
    with patch.object(d, "tavily_request", side_effect=[error, {"results": [ROW]}]) as provider, \
         patch("app.discovery.asyncio.sleep") as sleep, patch.dict(d.usage, clear=True):
        result = asyncio.run(d.find(REQUEST))
        assert result.results[0].title == ROW["title"]
        assert provider.call_count == 2
        assert provider.call_args_list[0] == provider.call_args_list[1]
        assert d.usage["retry_requests"] == 1
        assert not d.usage["rewrite_requests"]
        sleep.assert_awaited_once()
        if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429:
            sleep.assert_awaited_with(2)


@pytest.mark.parametrize("error", [status(400), status(401), status(403), status(429, "60"),
                                    ValueError("private")])
def test_no_retry_permanent_or_out_of_budget(error):
    with patch.object(d, "tavily_request", side_effect=error) as provider:
        with pytest.raises(Failure) as exc:
            asyncio.run(d.find(REQUEST))
        assert exc.value.code == "internal"
        provider.assert_called_once()


def test_retry_exhausted():
    with patch.object(d, "tavily_request", side_effect=status(502)) as provider, \
         patch("app.discovery.asyncio.sleep"):
        with pytest.raises(Failure) as exc:
            asyncio.run(d.find(REQUEST))
        assert exc.value.code == "internal"
        assert provider.call_count == 2


def test_rewrite_rate_limit_keeps_first(monkeypatch):
    monkeypatch.setenv("FIND_REWRITE", "1")
    with patch.object(d, "tavily_request", side_effect=[{"results": [ROW]}, status(429)]) as provider:
        result = asyncio.run(d.find(REQUEST))
        assert result.results[0].title == ROW["title"]
        assert provider.call_count == 2


def test_site_timeout_never_uses_public_provider():
    request = FindRequest(contract="agent-search/1", query="Orchid fees", role=None,
                          freshness=None, source={"search_url": "https://site.test/search"})
    with patch.object(d, "site_search", side_effect=TimeoutError()), \
         patch.object(d, "tavily_request") as provider:
        with pytest.raises(TimeoutError):
            asyncio.run(d.find(request))
        provider.assert_not_called()


def test_http_date_retry_after():
    with patch.object(d, "time", return_value=0):
        assert d.retry_delay(status(429, "Thu, 01 Jan 1970 00:00:05 GMT")) == 5

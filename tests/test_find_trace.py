import json
import logging
from time import perf_counter
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app import discovery as d
from app.main import app
from tests.test_backend import mock_http

SITE = "https://docs-secret123.sites.hack.produck.dev"
TARGET = SITE + "/catalog/search?sig=X%2Fy%2Bz&tag=one&tag=two&empty="
BODY = dict(contract="agent-search/1", role=None, freshness=None, query="privateword orchard")


@pytest.fixture
def logs(monkeypatch, caplog):
    monkeypatch.setenv("FIND_DIAGNOSTICS", "1")
    monkeypatch.setenv("FIND_REWRITE", "0")
    caplog.set_level(logging.INFO, logger=d.logger.name)
    return caplog


def events(logs):
    return " ".join(r.getMessage() for r in logs.records if r.name == d.logger.name)


@pytest.mark.parametrize("kind", ["html", "json", "array"])
def test_source_contract(monkeypatch, logs, kind):
    seen = []
    def handler(req):
        seen.append((req.method, req.headers["host"], req.url.raw_path, req.headers.get("cookie")))
        if kind == "html":
            return httpx.Response(200, text="""
                <article><header><a href="../fruit">Orchard</a></header>
                <p>Harvest details</p><time>2024-04-02</time></article>
                <div class="result"><a href="pears">Orchard pears</a>
                <p>Crop details</p><time datetime="2024-04-03"></time></div>
                <a href="//other.test/fruit">Orchard</a>""")
        data = [dict(url="../fruit", title="Orchard", description="Harvest details", date="2024-04-02"),
                dict(href="pears", title="Orchard pears", snippet="Crop details", published_date="2024-04-03"),
                dict(url="//other.test/fruit"), dict(url="#"), dict(url="javascript:void(0)")]
        if kind == "json":
            data = {"results":data}
        return httpx.Response(200, content=json.dumps(data).encode("utf-8-sig"),
                              headers={"content-type":"application/json"})
    mock_http(monkeypatch, handler)
    monkeypatch.setenv("FIND_REWRITE", "1")
    account = dict(username="personsecret", password="passwordsecret", cookie="sid=secret",
                   login_url=SITE+"/login")
    with patch.object(d,"tavily_request") as external, TestClient(app) as client:
        response = client.post("/find", json=dict(BODY, source={"search_url":TARGET}, account=account))
        external.assert_not_called()
    assert seen == [("GET", httpx.URL(SITE).host, httpx.URL(TARGET).raw_path, "sid=secret")]
    rows = {r["url"]: r for r in response.json()["results"]}
    assert set(rows) == {SITE+"/fruit", SITE+"/catalog/pears"}
    assert "Harvest details" in rows[SITE+"/fruit"]["why"]
    assert rows[SITE+"/fruit"]["date"] == "2024-04-02"
    assert "Crop details" in rows[SITE+"/catalog/pears"]["why"]
    assert rows[SITE+"/catalog/pears"]["date"] == "2024-04-03"
    line = events(logs)
    assert "benchmark" in line and '"final": 2' in line
    for secret in [*account.values(), "privateword", "secret123", "sig="]:
        assert secret not in line


def test_long_query_and_drops(logs):
    query = "According to the original annual report, " + "what was reported for orchard income in 2023? " * 15
    rows = [dict(url="https://example.test/a", title="Orchard", score=.8),
            dict(url="https://example.test/a#two", title="Orchard", score=.5),
            dict(url="https://example.test/b", title="Orchard", date="2999-01-01"),
            dict(url="https://example.test/c", title="Unrelated"),
            dict(url="javascript:bad"), dict(url="https://user:pw@example.test"),
            dict(url="https://example.test:99999/b"), dict(url=None)]
    with patch.object(d, "tavily_request", return_value={"results":rows}) as provider, TestClient(app) as client:
        start = perf_counter()
        response = client.post("/find", json=dict(BODY,query=query))
        elapsed = perf_counter()-start
    assert provider.call_args.kwargs["query"] == query.strip()
    assert len(response.json()["results"]) == 1
    assert len(response.content) <= 65536 and elapsed < 20
    line = events(logs)
    assert "orchard" not in line.lower()
    for field in ['"raw": 8','"valid": 4','"duplicates": 1','"date_filtered": 1','"irrelevant": 1','"final": 1']:
        assert field in line
    print("Mocked request",len(query.strip()),"characters",round(elapsed*1000,2),"ms",line)


def test_private_literals_and_invalid_scores():
    rows = [dict(url="http://127.0.0.1/a"), dict(url="http://[::1]/"),
            dict(url="http://localhost/"), dict(url="https://example.test/b",score="nan"),
            dict(url="https://example.test/a")]
    assert [r["url"] for r in d.safe_candidates(rows)] == ["https://example.test/a"]


def test_request_timings_and_opt_out(monkeypatch, logs):
    monkeypatch.delenv("FIND_DIAGNOSTICS")
    row = dict(url="https://sample.test/page", title="Orchard", score=.9)
    timings = []
    with patch.object(d, "tavily_request", return_value={"results":[row]}), TestClient(app) as client:
        for _ in range(10):
            start = perf_counter()
            assert len(client.post("/find", json=BODY).json()["results"]) == 1
            timings.append((perf_counter()-start)*1000)
    assert not events(logs)
    print("Mocked ms mean/max",sum(timings)/len(timings),max(timings))


def test_diagnostic_error_redaction(logs):
    exc = httpx.HTTPStatusError("secretkey", request=httpx.Request("POST",TARGET),
                                response=httpx.Response(401))
    with patch.object(d, "tavily_request", side_effect=exc), TestClient(app) as client:
        result = client.post("/find",json=BODY)
    assert result.json()["error"]["code"] == "internal"
    assert "authentication" in events(logs)
    for sensitive in ["secretkey","privateword","secret123"]:
        assert sensitive not in events(logs)+result.text

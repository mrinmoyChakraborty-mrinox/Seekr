"""Offline checks for the local zero-result diagnostic."""

import json
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app import diagnostics
from app.main import app
from tests.test_backend import mock_http

HOST = "demo-123.sites.hack.produck.dev"
BASE = dict(
    contract="agent-search/1",
    query="orchard",
    role=None,
    freshness=None,
    source={"search_url": f"https://{HOST}/search?sig=sampleSignature"},
)


@pytest.fixture
def run(tmp_path, monkeypatch):
    log = tmp_path / "requests.jsonl"
    monkeypatch.setattr(diagnostics, "LOG", log)
    monkeypatch.setenv("SEEKR_DIAGNOSTICS", "1")

    def send(body, mime="text/html", status=200, **kwargs):
        mock_http(
            monkeypatch,
            lambda req: httpx.Response(
                status, content=body, headers={"Content-Type": mime}
            ),
        )
        with (
            patch("app.discovery.tavily_request") as provider,
            TestClient(app) as client,
        ):
            reply = client.post("/find", json=dict(BASE, **kwargs)).json()
            provider.assert_not_called()
        return reply, json.loads(
            log.read_text().splitlines()[-1]
        ) if log.exists() else {}

    return send


def test_preview_after_ranking(run):
    raw = b'{"items":[{"url":"/unrelated","title":"Other subject"}]}'
    result, log = run(raw, "application/json; charset=utf-8")
    assert result == {"results": []}
    assert log["empty_search"] == dict(
        status=200, content_type="application/json", body=raw.decode(), truncated=False
    )


def test_private_fields(run):
    account = dict(
        username="sampleUser",
        password="samplePassword",
        login_url=f"https://{HOST}/login",
        cookie="sid=sampleCookie",
    )
    body = f"""<p>Nothing found</p><p>{HOST} sampleSignature sampleCookie sampleUser samplePassword</p>
    <input value="inputSecret"><script>scriptSecret</script>
    https://bench.hack.produck.dev/run#resultSecret
    Set-Cookie: abc=headerSecret
    api_key=keySecret
    team_pass=teamSecret
    password=otherSecret
    """
    _, log = run(body.encode(), account=account)
    assert "Nothing found" in log["empty_search"]["body"]
    for value in (HOST, "sample", "Secret", "/run#"):
        assert value not in json.dumps(log)


@pytest.mark.parametrize("status", [200, 404, 410])
def test_limit(run, status):
    raw = b"x" * 20479 + "\u20ac".encode() + b"trailing"
    result, log = run(raw, "text/plain", status)
    assert result == {"results": []}
    preview = log["empty_search"]
    assert preview["body"] == "x" * 20479
    assert preview["status"] == status and preview["truncated"]


def test_disabled(run, monkeypatch):
    monkeypatch.setenv("SEEKR_DIAGNOSTICS", "0")
    assert run(b"No results") == ({"results": []}, {})


def test_nonempty_and_errors_excluded(run):
    result, log = run(b'<a href="/post">Orchard guide</a>')
    assert result["results"] and "empty_search" not in log
    result, log = run(b"Denied", status=403)
    assert "error" in result and "empty_search" not in log

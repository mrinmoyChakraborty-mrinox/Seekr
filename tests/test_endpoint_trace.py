import json
from fastapi.testclient import TestClient
from app import trace
from tests.fixture_app import app


def test_opt_in_and_errors(tmp_path, monkeypatch):
    target = tmp_path / "traces.jsonl"
    monkeypatch.setattr(trace, "TRACE_FILE", target)
    monkeypatch.setenv("SEEKR_DIAGNOSTICS", "0")
    monkeypatch.delenv("TRACE", raising=False)
    base = dict(contract="agent-search/1", query="Guide", role=None, freshness=None)
    with TestClient(app) as client:
        before = client.post("/find", json=base).json()
        assert not target.exists()
        monkeypatch.setenv("TRACE", "1")
        assert before == client.post("/find", json=base).json()
        client.post("/open", json={})
    rows = list(map(json.loads, target.read_text().splitlines()))
    assert rows[0]["result_urls"] == [before["results"][0]["url"]]
    assert rows[1]["error"]["code"] == "unsupported"


def test_trace_masks_echoes(tmp_path, monkeypatch):
    target = tmp_path / "traces.jsonl"
    monkeypatch.setattr(trace, "TRACE_FILE", target)
    monkeypatch.setenv("TEAM_PASS", "fixtureTeam")
    url = "https://demo-fixtureHost.sites.hack.produck.dev/page?sig=fixtureSig"
    req = dict(
        account=dict(
            username="fixtureUser",
            password="fixturePass",
            cookie="sid=fixtureCookie",
            login_url=url,
        ),
        url=url,
    )
    content = "a" * 60000 + " fixtureTeam fixtureUser fixturePass fixtureCookie " + url
    trace.append_trace(
        "/open", "example", json.dumps(req), json.dumps(dict(content=content))
    )
    row = target.read_text()
    assert "fixture" not in row and "a" * 60000 in row and "masked.sites" in row

import json
from unittest.mock import AsyncMock

import httpx
from fastapi.testclient import TestClient
from app import diagnostics
from app.main import app
from tests.test_backend import mock_http

URL = "https://forum-privatekey.sites.hack.produck.dev/page"
BASE = dict(contract="agent-search/1", url=URL)
ACCOUNT = dict(
    username="privateuser",
    password="privatepass",
    cookie="sid=privatecookie",
    login_url=URL + "/login",
)


def test_diagnostic_privacy_and_authorized_retry(monkeypatch, tmp_path):
    log = tmp_path / "requests.jsonl"
    monkeypatch.setattr(diagnostics, "LOG", log)
    monkeypatch.setenv("SEEKR_DIAGNOSTICS", "1")

    def handler(req):
        if req.method == "POST":
            return httpx.Response(
                200, headers={"Set-Cookie": "sid=fresh; Secure; Path=/"}
            )
        if req.url.path == "/search":
            return httpx.Response(
                200, json={"results": [dict(title="privatequery", url=URL)]}
            )
        if req.headers.get("cookie") == "sid=fresh":
            return httpx.Response(200, content=b"<p>privateanswer</p>")
        return httpx.Response(
            200,
            content=b"<main><p>Public intro</p><p>14 replies. Log in to see them</p></main>",
        )

    mock_http(monkeypatch, handler)
    with TestClient(app) as client:
        found = client.post(
            "/find",
            json=dict(
                contract=BASE["contract"],
                query="privatequery",
                role=None,
                freshness=None,
                source={"search_url": URL.replace("/page", "/search")},
            ),
        ).json()
        req = dict(BASE, url=found["results"][0]["url"], account=ACCOUNT)
        item = client.post("/inspect", json=dict(req, query="privatequery")).json()[
            "outline"
        ][0]
        opened = client.post("/open", json=dict(req, slice_id=item["slice_id"])).json()
        assert opened["content"] == "privateanswer"
        client.post("/inspect", json=dict(BASE, query="privatequery"))
        client.post("/open", json=dict(BASE, slice_id="privatemissing"))
        client.post("/inspect", json=dict(BASE, query=23))
    text = log.read_text()
    assert (
        "private" not in text and "fresh" not in text and item["slice_id"] not in text
    )
    find, inspect, opened, gate, error, invalid = map(json.loads, text.splitlines())
    assert find["results"] == 1
    assert inspect["extracted_slices"] == inspect["returned_slices"] == 1
    assert inspect["source_statuses"] == [200, 200, 200]
    assert opened["kind"] == "section" and opened["slice_bytes"] == 13
    assert gate["warnings"] == ["login_required"]
    assert error["error"] == "not_found" and invalid["error"] == "unsupported"
    assert all(
        r["status"] == 200 and r["elapsed_ms"] >= 0 and r["estimated_tokens"] > 0
        for r in (find, inspect, opened)
    )


def test_rendered_login_keeps_warning(monkeypatch):
    mock_http(
        monkeypatch,
        lambda r: httpx.Response(
            200, content=b"<main>Loading...</main><script src='/app.js'></script>"
        ),
    )
    monkeypatch.setattr(
        "app.outline.render",
        AsyncMock(
            return_value="<main><p>Discussion</p><p>Only registered users can view replies</p></main>"
        ),
    )
    with TestClient(app) as c:
        result = c.post("/inspect", json=dict(BASE, query="reply")).json()
    assert "login_required" in {w["code"] for w in result["warnings"]}


def test_hidden_gate(monkeypatch):
    mock_http(
        monkeypatch,
        lambda r: httpx.Response(
            200,
            content=b'<main><p>Discussion</p><div data-auth-required="true" hidden>restrictedcontent</div></main>',
        ),
    )
    with TestClient(app) as c:
        result = c.post("/inspect", json=dict(BASE, query="discussion")).json()
        assert result["warnings"][0]["code"] == "login_required"
        content = c.post(
            "/open", json=dict(BASE, slice_id=result["outline"][0]["slice_id"])
        ).json()["content"]
        assert "restrictedcontent" not in content

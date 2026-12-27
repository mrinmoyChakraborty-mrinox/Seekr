"""Integration tests for both search entry points."""

import unittest
from importlib.util import find_spec
from unittest.mock import patch


@unittest.skipUnless(find_spec("fastapi"), "FastAPI unavailable")
class HTTPTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from app.main import app

        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.body = dict(
            contract="agent-search/1", query="abc", role=None, freshness=None
        )

    def test_request(self):
        with patch("app.discovery.public_search", return_value=[]):
            response = self.client.post("/find", json=self.body)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"results": []})

    def test_redaction(self):
        result = self.client.post("/find", json={"password": "secret"})
        self.assertNotIn("secret", result.text)
        self.assertEqual(result.json()["error"]["code"], "unsupported")
        with patch("app.discovery.public_search", side_effect=TimeoutError("secret")):
            result = self.client.post("/find", json=self.body)
            self.assertNotIn("secret", result.text)
            self.assertEqual(result.json()["error"]["code"], "internal")

    def test_utf8_response_bytes(self):
        sample = "abc \u2014 It\u2019s \u00b7 \u09ac\u09be\u0982\u09b2\u09be"
        row = dict(url="https://fiction.test/a", title=sample, content=sample)
        with patch("app.discovery.public_search", return_value=[row]):
            response = self.client.post("/find", json=self.body)
        self.assertIn(sample.encode("utf-8"), response.content)
        self.assertEqual(response.json()["results"][0]["title"], sample)
        self.assertIn(sample, response.json()["results"][0]["why"])

    def test_private_routing(self):
        site = "https://demo-abc.sites.hack.produck.dev"
        account = dict(
            username="sample",
            password="fixture",
            login_url=site + "/login",
            cookie="sid=fixture",
        )
        with patch("app.discovery.tavily_request") as provider:
            for fields in [
                dict(account=account),
                dict(query=site.upper()),
                dict(query=site.replace(".", "%2E")),
                dict(query="https://user:pass@example.org"),
                dict(source={"search_url": "https://example.org"}),
            ]:
                reply = self.client.post("/find", json={**self.body, **fields}).json()
                self.assertEqual(reply["error"]["code"], "blocked")
            from app.access import Page

            target = site + "/search?sig=ab%2Fcd"
            with patch(
                "app.discovery.Access.get",
                return_value=Page(target, b"[]", "application/json"),
            ) as fetch:
                reply = self.client.post(
                    "/find",
                    json=dict(
                        self.body, account=account, source={"search_url": target}
                    ),
                ).json()
                self.assertEqual(reply, {"results": []})
                # The exact URL first, then one retry that carries the query.
                asked = [c.args[0] for c in fetch.await_args_list]
                self.assertEqual(len(asked), 2)
                self.assertEqual(asked[0], target)
                self.assertTrue(asked[1].startswith(target + "&q="))
            provider.assert_not_called()


def test_dotenv_provider(tmp_path, monkeypatch):
    import httpx

    from app import discovery

    config = tmp_path / ".env"
    config.write_text("TAVILY_API_KEY=fixture-only", encoding="utf-8-sig")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(discovery, "ENV_FILE", config)

    def fake(self, url, *, headers, json):
        assert url == "https://api.tavily.com/search"
        assert headers == {"Authorization": "Bearer fixture-only"}
        assert set(json) == {
            "query",
            "max_results",
            "search_depth",
            "include_usage",
            "include_published_date",
        }
        return httpx.Response(
            200, json={"results": []}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(httpx.Client, "post", fake)
    assert discovery.public_search("sample") == []


@patch.dict("os.environ", FIND_REWRITE="0")
def test_standalone_and_shared_routes():
    from fastapi.testclient import TestClient

    from app.find import app as standalone
    from app.main import app as shared

    body = dict(contract="agent-search/1", query="abc", role=None, freshness=None)
    for server, paths in [
        (standalone, {"/find"}),
        (shared, {"/find", "/inspect", "/open"}),
    ]:
        assert set(server.openapi()["paths"]) == paths
        with (
            TestClient(server) as client,
            patch("app.discovery.public_search", return_value=[]) as provider,
        ):
            assert client.post("/find", json=body).json() == {"results": []}
            provider.assert_called_once()
            assert (
                client.post("/find/", json=body, follow_redirects=False).status_code
                == 404
            )
            assert (
                client.post("/find", json={}).json()["error"]["code"] == "unsupported"
            )

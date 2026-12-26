"""FastAPI integration tests for environments with requirements-find installed."""
import unittest
from unittest.mock import patch
from importlib.util import find_spec


@unittest.skipUnless(find_spec("fastapi"), "FastAPI unavailable")
class HTTPTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from app.main import app
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.body = dict(contract="agent-search/1", query="abc", role=None, freshness=None)

    def test_request(self):
        with patch("app.discovery.public_search", return_value=[]):
            response = self.client.post("/find",json=self.body)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json(),{"results":[]})

    def test_redaction(self):
        result = self.client.post("/find",json={"password":"secret"})
        self.assertNotIn("secret",result.text)
        self.assertEqual(result.json()["error"]["code"],"unsupported")
        with patch("app.discovery.public_search",side_effect=TimeoutError("secret")):
            result = self.client.post("/find",json=self.body)
            self.assertNotIn("secret",result.text)
            self.assertEqual(result.json()["error"]["code"],"internal")


    def test_utf8_response_bytes(self):
        sample = "abc \u2014 It\u2019s \u00b7 \u09ac\u09be\u0982\u09b2\u09be"
        row = dict(url="https://fiction.test/a", title=sample, content=sample)
        with patch("app.discovery.public_search", return_value=[row]):
            response = self.client.post("/find", json=self.body)
        self.assertIn(sample.encode("utf-8"), response.content)
        self.assertEqual(response.json()["results"][0]["title"], sample)
        self.assertIn(sample, response.json()["results"][0]["why"])

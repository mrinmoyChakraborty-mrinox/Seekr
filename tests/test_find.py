import asyncio
import unittest
from datetime import date
from unittest.mock import Mock, patch

import httpx
import pytest
from pydantic import ValidationError

from app.discovery import baseline, find, public_search, site_search, usage
from app.ranking import encode, rank
from app.schemas import Account, Failure, FindRequest
from tests.test_backend import mock_http


def valid(body):
    try:
        FindRequest(**body)
    except ValidationError:
        return False
    return True


def discover(body):
    return asyncio.run(find(FindRequest(**body)))


def pair(a, b):
    return [
        dict(
            title=t,
            url=f"https://example.org/{i}",
            score=0.8 - i * 0.1,
            content="Text evidence",
        )
        for i, t in enumerate((a, b))
    ]


cases = [
    ("Cloud services", "finance", pair("Cloud services SDK", "Cloud services pricing")),
    (
        "Cloud services",
        "engineering",
        pair("Cloud services pricing", "Cloud services SDK"),
    ),
    ('"red apple"', None, pair("Apple red", "Red apple")),
    ("Policy", None, pair("Policy superseded", "Policy effective 2024-01-01")),
    ("Queue", None, pair("Queue affiliate", "Queue measured latency")),
]


class FindTests(unittest.TestCase):
    def test_baseline(self):
        client = Mock()
        hits = 0
        for q, role, rows in cases:
            client.search.return_value = {"results": rows, "usage": {"credits": 1}}
            result = baseline(public_search(q, client=client))
            hits += result[0]["url"] == rows[1]["url"]
            self.assertEqual(result[0]["why"], "Text evidence")
        print("Provider order top-1:", hits, "/", len(cases))
        self.assertEqual(client.search.call_count, len(cases))


SITE = "https://demo-abc.sites.hack.produck.dev"
BODY = dict(
    contract="agent-search/1", query="  Cloud   services ", role=None, freshness=None
)
ACCOUNT = dict(
    username="user", password="secret", cookie="sid=test", login_url=SITE + "/login"
)


class RankingTests(unittest.TestCase):
    def test_comparison(self):
        hits = sum(
            rank(rows, q, role)[0]["url"] == rows[1]["url"] for q, role, rows in cases
        )
        print("Ranked top-1:", hits, "/", len(cases))
        self.assertEqual(hits, len(cases))

    def test_same_input(self):
        rows = pair("Cloud services SDK", "Cloud services pricing")
        for i, role in enumerate(("engineering", "finance")):
            self.assertEqual(
                rank(rows, "Cloud services", role)[0]["title"], rows[i]["title"]
            )

    def test_dates(self):
        rows = pair("Policy v1", "Policy v2")
        rows[0]["date"] = "2025-01-01"
        rows[1]["date"] = "2025-01-09"
        self.assertEqual(rank(rows, "Policy as of 2025-01-02")[0]["title"], "Policy v1")
        self.assertEqual(
            rank(rows, "Policy", days=2, today=date(2025, 1, 10))[0]["title"],
            "Policy v2",
        )
        self.assertEqual(rank(rows, "Policy v2")[0]["title"], "Policy v2")

    def test_limits(self):
        rows = [
            dict(title="火" * 3000, url=f"https://example.org/{i}", content="火" * 500)
            for i in range(15)
        ]
        results = rank(rows, "火" * 3000)
        print("UTF-8 bytes:", len(encode(results)), "results:", len(results))
        self.assertTrue(0 < len(encode(results)) <= 65536)
        self.assertEqual(len(results[0]["why"]), 300)
        self.assertEqual(set(results[0]), {"url", "title", "date", "why", "trust"})
        self.assertEqual(len(rank([dict(r, title="A") for r in rows], "A")), 10)

    def test_duplicates(self):
        rows = pair("A", "A")
        rows[1]["url"] = rows[0]["url"] + "?utm_source=test#fragment"
        self.assertEqual(len(rank(rows, "A")), 1)
        self.assertEqual(rank([], "A"), [])

    def test_validation(self):
        self.assertTrue(valid(BODY))
        for days in (0, -1, True, 1.5):
            self.assertFalse(valid(dict(BODY, freshness=dict(max_age_days=days))))
        self.assertFalse(valid(dict(BODY, account={})))

    @patch.dict("os.environ", FIND_REWRITE="0")
    @patch("app.discovery.public_search", return_value=[])
    def test_depth(self, search):
        discover(BODY)
        search.assert_called_once_with("Cloud services", "basic")
        discover(dict(BODY, freshness=dict(max_age_days=7)))
        search.assert_called_with("Cloud services", "advanced")

    def test_usage(self):
        client = Mock()
        client.search.return_value = dict(results=[], usage=dict(credits=2))
        with patch.dict(usage, clear=True):
            public_search("a", "advanced", client)
            client.search.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                public_search("b", client=client)
            self.assertEqual(
                (
                    usage["requests"],
                    usage["reported_credits"],
                    usage["unknown_cost_requests"],
                ),
                (2, 2, 1),
            )

    def test_direct(self):
        cookies = []
        url = SITE + "/search?token=x%2Fy&k=1&k=2"

        def handler(req):
            cookies.append(req.headers.get("cookie"))
            self.assertEqual(req.headers["host"], httpx.URL(SITE).host)
            self.assertEqual(req.url.raw_path, httpx.URL(url).raw_path)
            return httpx.Response(
                200,
                text='<li><a href="/doc">A</a> B</li><a href="https://else.org">No</a>',
            )

        with pytest.MonkeyPatch.context() as mp:
            mock_http(mp, handler)
            for account in (Account(**ACCOUNT), None):
                rows = asyncio.run(site_search(url, account))
                self.assertEqual([r["url"] for r in rows], [SITE + "/doc"])
        self.assertEqual(cookies, ["sid=test", None])

    def test_blocked(self):
        for url in ("http://127.0.0.1", SITE + ".invalid", SITE + "@example.org"):
            with self.assertRaises(Failure):
                asyncio.run(site_search(url))
        with self.assertRaises(Failure):
            asyncio.run(
                site_search(
                    SITE, Account(**dict(ACCOUNT, login_url="https://example.org"))
                )
            )

    def test_weights(self):
        with patch.dict("os.environ", FIND_WEIGHTS='{"role":0}'):
            self.assertEqual(
                rank(cases[0][2], "Cloud services", "finance")[0]["title"],
                "Cloud services SDK",
            )

    def test_trust_preserves_high_score_differences(self):
        rows = pair("Orchid cost fees", "Orchid cost fees")
        for row in rows:
            row.update(date="2025-03-01", content="measured dataset")
        first, second = rank(rows, "Orchid cost", "finance", today=date(2025, 3, 1))
        self.assertLess(first["trust"], 1)
        self.assertGreater(first["trust"], second["trust"])

    def test_role_requires_more_than_query_overlap(self):
        rows = pair("Orchid pricing", "Orchid pricing billing")
        first, second = rank(rows, "Orchid pricing", "finance")
        self.assertIn("Role match", first["why"])
        self.assertNotIn("Role match", second["why"])

    def test_phrase_cannot_span_title_and_snippet(self):
        row = dict(
            url="https://example.org/doc", title="Silver", content="Lake conditions"
        )
        self.assertNotIn("Exact match", rank([row], "Silver Lake")[0]["why"])

    def test_url_fallback_is_not_text_evidence(self):
        row = dict(url="https://example.org/orchid", score=0.5, content="A garden")
        self.assertNotIn("Exact match", rank([row], "orchid")[0]["why"])

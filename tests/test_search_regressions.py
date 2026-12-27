"""Offline tests for scoped search fallback and complementary public searches."""

import json
from datetime import date
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.access import Page
from app.discovery import focused_searches
from app.main import app
from app.ranking import query_date

SITE = "https://demo-123.sites.hack.produck.dev"
BASE = dict(contract="agent-search/1", role=None, freshness=None)


def scoped(rows, query="garden policy as of 15 December 2025"):
    url = SITE + "/search"
    page = Page(url, json.dumps({"items": rows}).encode(), "application/json")
    with (
        TestClient(app) as client,
        patch("app.discovery.Access.get", return_value=page),
        patch("app.discovery.tavily_request") as external,
    ):
        reply = client.post(
            "/find", json=dict(BASE, query=query, source={"search_url": url})
        )
        external.assert_not_called()
        return reply.json()["results"]


@pytest.mark.parametrize(
    "row",
    [
        {"title": "Garden policy", "date": "2026-01-01"},
        {"date": "2026-01-01"},
        {
            "date": "2026-01-01",
            "effective_date": "2025-01-01",
            "title": "Garden policy",
        },
        {"date": "2024-01-01", "effective_until": "2025-01-01"},
        {"title": "Mechanical engineering"},
    ],
)
def test_excluded_candidates_stay_excluded(row):
    assert scoped([dict(row, url="/garden")]) == []


def test_sparse_links_require_topic_and_origin():
    rows = scoped(
        [
            {"url": "/garden"},
            {"url": "/mechanical"},
            {"url": "https://other.test/garden"},
        ]
    )
    assert [row["url"] for row in rows] == [SITE + "/garden"]


def test_on_date_filters_and_preserves_reporting_periods():
    assert query_date("Rules on 15 December 2025") == date(2025, 12, 15)
    assert query_date("Balance sheet on 15 December 2025") is None
    rows = scoped(
        [
            {"url": "/old", "title": "Rules", "date": "2025-12-15"},
            {"url": "/new", "title": "Rules", "date": "2025-12-16"},
        ],
        "Rules on 15 December 2025",
    )
    assert [row["url"] for row in rows] == [SITE + "/old"]


def test_two_independent_questions_reach_provider(monkeypatch):
    monkeypatch.setenv("FIND_REWRITE", "1")
    query = "Who designed the bridge and when did the museum open?"
    answers = [
        {
            "results": [
                {
                    "url": "https://example.org/bridge",
                    "title": "Who designed the bridge",
                }
            ]
        },
        {
            "results": [
                {
                    "url": "https://example.org/museum",
                    "title": "When did the museum open",
                }
            ]
        },
    ]
    with (
        TestClient(app) as client,
        patch("app.discovery.tavily_request", side_effect=answers) as provider,
    ):
        rows = client.post("/find", json=dict(BASE, query=query)).json()["results"]
    assert [call.kwargs["query"] for call in provider.call_args_list] == [
        "Who designed the bridge",
        "when did the museum open",
    ]
    assert {row["url"] for row in rows} == {
        "https://example.org/bridge",
        "https://example.org/museum",
    }
    assert focused_searches("Who designed the bridge and when was it built?")[1] is None
    assert (
        "biography"
        in focused_searches("Who was the bridge named after and when was she born?")[1]
    )

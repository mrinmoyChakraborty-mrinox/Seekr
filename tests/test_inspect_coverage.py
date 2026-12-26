"""Offline regression cases for the inspect/open boundary."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.access import Access, Page
from app.main import app

URL = "https://example.org/statement"
BASE = dict(contract="agent-search/1", url=URL)


@pytest.fixture
def inspect_page(monkeypatch):
    with TestClient(app) as client:

        def run(html, query):
            monkeypatch.setattr(
                Access,
                "get",
                AsyncMock(
                    return_value=Page(URL, html.encode(), "text/html", reusable=True)
                ),
            )
            result = client.post("/inspect", json=dict(BASE, query=query)).json()

            def read(item):
                return client.post(
                    "/open", json=dict(BASE, slice_id=item["slice_id"])
                ).json()["content"]

            return result, read

        yield run


def test_general_query_keeps_final_total(inspect_page):
    html = (
        '<table aria-describedby="units"><thead><tr><th>Inventory</th><th>2024</th></tr></thead>'
        + "".join(
            f"<tr><td>Region {i}</td><td>{i + 200}</td></tr>" for i in range(3000)
        )
        + '<tr><td>Grand total</td><td>5098500</td></tr></table><p id="units">Units: thousands</p>'
    )
    result, read = inspect_page(html, "inventory 2024")
    assert len(result["outline"]) <= 15
    last = next(item for item in result["outline"] if "Grand total" in item["title"])
    content = read(last)
    assert "Grand total | 5098500" in content and "Units: thousands" in content


def test_carried_labels_and_headers(inspect_page):
    html = (
        '<h2>Balance sheets (USD millions)</h2><table><tr><th colspan="3">Financial position</th></tr><tr><th>Division</th><th>Metric</th><th>2025</th></tr><tr><td rowspan="400">West</td><td>Value 0</td><td>10</td></tr>'
        + "".join(
            f"<tr><td>Value {i}</td><td>{i + 10}</td></tr>" for i in range(1, 400)
        )
        + "</table>"
    )
    result, read = inspect_page(html, "Value 399")
    content = read(result["outline"][0])
    for label in [
        "USD millions",
        "Financial position",
        "Division | Metric | 2025",
        "West | Value 399 | 409",
    ]:
        assert label in content


@pytest.mark.parametrize(
    "first,second",
    [
        ("Merchandise inventories", "Total current assets"),
        ("Inventory", "Total current assets"),
        ("Cash and cash equivalents", "Short-term investments"),
    ],
)
def test_separate_metrics_and_years(inspect_page, first, second):
    def statement(year):
        return (
            f"<h2>Consolidated balance sheets</h2><table><tr><td>Metric</td><td>{year}</td><td>{year - 1}</td></tr><tr><td>{first}</td><td>140</td><td>120</td></tr>"
            + "".join(
                f"<tr><td>Other line {i}</td><td>3</td><td>5</td></tr>"
                for i in range(500)
            )
            + f"<tr><td>{second}</td><td>220</td><td>180</td></tr></table>"
        )

    result, read = inspect_page(
        statement(2022) + statement(2025),
        f"Balance sheets {first} and {second} 2025 2024",
    )
    evidence = [read(item) for item in result["outline"][:2]]
    assert all("Metric | 2025 | 2024" in text for text in evidence)
    assert any(first + " | 140 | 120" in text for text in evidence)
    assert any(second + " | 220 | 180" in text for text in evidence)


@pytest.mark.parametrize(
    "notice,expected",
    [
        ("14 replies. Authentication required.", True),
        ("Replies are only visible to registered users.", True),
        ("You must be logged in to read the replies.", True),
        ("14 replies. Sign in to post a comment.", False),
    ],
)
def test_reply_gate(inspect_page, notice, expected):
    result, _ = inspect_page(
        "<main><p>Public question.</p><div>" + notice + "</div></main>", "question"
    )
    assert any(w["code"] == "login_required" for w in result["warnings"]) == expected


def test_quotation(inspect_page):
    result, read = inspect_page(
        "<blockquote>The term is <em>not</em> valid.</blockquote><p>Except for:<br>Prior claims.</p>",
        "valid",
    )
    assert (
        read(result["outline"][0])
        == "The term is not valid.\nExcept for:\nPrior claims."
    )


def test_multiple_row_groups_and_notes(inspect_page):
    rows = "".join(f"<tr><td>Product {i}</td><td>{i}</td></tr>" for i in range(350))
    html = (
        "<table><thead><tr><th>Zone</th><th>Product</th><th>Value</th></tr></thead>"
        '<tbody><tr><td rowspan="0">North</td><td>First</td><td>1</td></tr>'
        + rows
        + '</tbody><tbody><tr><td>South</td><td>Final<a href="#basis">*</a></td><td>77</td></tr></tbody></table>'
        '<p id="basis">Excludes returns</p><p id="other">Unrelated note</p>'
    )
    result, read = inspect_page(html, "Final South")
    text = read(next(item for item in result["outline"] if item["kind"] == "table"))
    assert "North | Product 349 | 349" in text
    assert "South | Final * | 77" in text and "North | South" not in text
    assert "Note: Excludes returns" in text and "Unrelated note" not in text


def test_ranked_rows_with_spacers(inspect_page):
    tables = "".join(
        f"<h2>Results</h2><table><tr><th>Rank</th><th>Country</th><th>Silver</th><th>Bronze</th></tr><tr><td>{i}</td><td>Team{i}</td><td>3</td><td>4</td></tr></table>"
        for i in range(40)
    )
    result, read = inspect_page(tables, "Team32 and Team39 silver bronze")
    opened = [read(item) for item in result["outline"][:3]]
    assert all(
        any(f"{i} | Team{i} | 3 | 4" in text for text in opened) for i in [32, 39]
    )


def test_overall_before_group(inspect_page):
    def results(name, value):
        return f"<h2>{name}</h2><table><tr><th>Team</th><th>GF</th><th>GA</th></tr><tr><td>Harbour</td><td>{value}</td><td>1</td></tr></table>"

    result, read = inspect_page(
        results("Group A", 3) + results("Overall standings", 9), "Harbour tournament GF"
    )
    assert "Harbour | 9 | 1" in read(result["outline"][0])


def test_optional_sign_in_button(inspect_page):
    result, _ = inspect_page(
        '<main><p>Answer available</p><button data-auth-required="true">Post reply</button></main>',
        "answer",
    )
    assert not result["warnings"]


@pytest.mark.parametrize(
    "notice, expected",
    [
        ("7 replies hidden. Sign in to reveal them.", True),
        ("Log in or sign up to unlock the remaining replies.", True),
        ("Replies are restricted to members.", True),
        ('<div data-reply-count="7" data-access="members"></div>', True),
        ("7 replies. Log in to add a reply.", False),
        ("7 replies. Thread locked for new posts.", False),
        ('<div data-reply-count="0" data-access="members"></div>', False),
    ],
)
def test_partial_discussion(inspect_page, notice, expected):
    result, read = inspect_page(
        "<main><p>Public question.</p>" + notice + "</main>", "question"
    )
    assert any(w["code"] == "login_required" for w in result["warnings"]) == expected
    assert "Public question" in read(result["outline"][0])


def test_metric_year_coverage(inspect_page):
    def table(year, label, value):
        return (
            f"<table><caption>Balance sheets (USD millions)</caption>"
            f"<tr><th>Metric</th><th>{year}</th></tr>"
            f"<tr><td>{label}</td><td>{value}</td></tr></table>"
        )

    html = table(2024, "Total current assets", 901) * 18 + table(2021, "Inventory", 40)
    html += table(2024, "Merchandise inventories", 123)
    html += table(2023, "Inventory", 100) + table(2023, "Total current assets", 812)
    result, read = inspect_page(
        html, "Inventory and total current assets for 2024 and 2023"
    )
    evidence = [read(item) for item in result["outline"][:4]]
    for year, value in [(2024, 123), (2024, 901), (2023, 100), (2023, 812)]:
        assert any(
            str(year) in text and str(value) in text and "USD millions" in text
            for text in evidence
        )


def test_combined_metric_title(inspect_page):
    result, read = inspect_page(
        "<table><tr><th>Metric</th><th>2024</th><th>2023</th></tr>"
        "<tr><td>Inventories</td><td>12</td><td>10</td></tr>"
        "<tr><td>Total current assets</td><td>99</td><td>75</td></tr></table>",
        "Inventory and total current assets 2024 and 2023",
    )
    item = result["outline"][0]
    assert "Inventories" in item["title"] and "Total current assets" in item["title"]
    assert "Inventories | 12 | 10" in read(item)


@pytest.mark.parametrize("fault", ["timeout", "429", "403", "long_delay"])
def test_inspect_fetch_recovery(monkeypatch, fault):
    import httpx
    from tests.test_backend import mock_http

    calls = []

    def handler(req):
        calls.append(req.method)
        if len(calls) == 1:
            if fault == "timeout":
                raise httpx.ReadTimeout("private")
            if fault == "403":
                return httpx.Response(403)
            return httpx.Response(
                429, headers={"Retry-After": "60" if fault == "long_delay" else "0"}
            )
        return httpx.Response(200, content=b"<h1>Recovered</h1>")

    mock_http(monkeypatch, handler)
    with TestClient(app) as client:
        result = client.post("/inspect", json=dict(BASE, query="recovered")).json()
    if fault in {"403", "long_delay"}:
        assert calls == ["GET"] and "error" in result
    else:
        assert calls == ["GET", "GET"] and result["outline"][0]["title"] == "Recovered"

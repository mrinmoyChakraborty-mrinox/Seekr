from app.ranking import rank


def page(path, title, content="", score=0.8, **meta):
    return dict(
        url="https://" + path, title=title, content=content, score=score, **meta
    )


def wins(query, winner, loser):
    assert rank([loser, winner], query)[0]["url"] == winner["url"]


def test_authority_over_recent_seo():
    wins(
        "Lunara stream pricing",
        page("docs.lunara.test/pricing", "Stream pricing", "Fees per event", 0.35),
        page(
            "tips.test/blog",
            "Lunara stream pricing",
            "Lunara stream pricing " * 6,
            1,
            date="2026-01-01",
        ),
    )


def test_wrong_topic_official():
    wins(
        "Lunara stream pricing",
        page("unknown.test/a", "Lunara stream pricing", score=0.35),
        page("lunara.test/jobs", "Lunara careers", score=1),
    )


def test_deceptive_subdomain():
    wins(
        "Lunara stream pricing",
        page("lunara.test/rates", "Stream pricing", score=0.6),
        page("lunara.unrelated.test/blog", "Lunara stream pricing", score=0.9),
    )


def test_independent_measurements():
    wins(
        "Lunara independent benchmark",
        page("lab.test/a", "Lunara benchmark", "Measured latency and methodology"),
        page("lunara.test/ad", "Lunara independent benchmark", score=1),
    )


def test_documentation_version():
    current = page("docs.valora.test/stable", "Valora sorting documentation")
    old = page(
        "docs.valora.test/2.4/", "Valora 2.4.1 sorting documentation", "Archived"
    )
    wins("Valora sorting documentation", current, old)
    wins("Valora 2.4 sorting documentation", old, current)


def test_requested_year():
    wins(
        "Valora documentation 2021",
        page("archive.test/doc", "Valora documentation 2021"),
        page("docs.valora.test/doc", "Valora documentation 2024"),
    )


def test_investor_page():
    wins(
        "Marova annual report",
        page("investors.marova.test/reports", "Marova annual report", score=0.2),
        page("library.test/a", "Marova annual report", score=1),
    )


def test_wrong_entity():
    wins(
        "Marova 2021 annual report",
        page("cdn.test/report", "", "2021 Annual Report Marova", 0.4),
        page("investors.marova.test/plan", "Marova investment plan 2021 annual report"),
    )


def test_reporting_period_over_filing_year():
    right = page(
        "cdn.test/a",
        "Marova annual report",
        "Fiscal year ended December 31, 2021",
        published_date="2022-02-11",
        filing_date="2022-02-10",
    )
    wrong = page(
        "investors.marova.test/b",
        "Marova 2021 annual report",
        "Period of report 2020-12-31",
        filing_date="2021-03-03",
    )
    result = rank([wrong, right], "Marova 2021 annual report")[0]
    assert result["url"] == right["url"]
    assert result["date"] == "2022-02-11"


def test_filing_is_not_publication():
    item = page(
        "a.test/doc",
        "Marova annual report",
        reporting_year=2021,
        filing_date="2022-02-11",
    )
    result = rank([item], "Marova 2021 annual report")[0]
    assert result["date"] is None
    assert "Requested year" in result["why"]


def test_near_duplicates():
    body = "Daily service runs from the central station to the north gate every 15 minutes on weekdays"
    rows = [
        page("rail.test/map", "Route map", body),
        page("www.rail.test/home", "Route map", body + " today"),
        page("rail.test/changes", "Route map", body.replace("15", "20")),
        page("else.test/map", "Route map", body),
    ]
    assert [r["url"] for r in rank(rows, "route map")] == [
        r["url"] for r in rows if r != rows[1]
    ]


def test_numeric_release_order():
    wins(
        "Valora sorting documentation",
        page("docs.valora.test/2.10/", "Valora 2.10 sorting documentation", score=0.3),
        page("docs.valora.test/2.9/", "Valora 2.9 sorting documentation", score=1),
    )


def test_official_wrong_document_type():
    wins(
        "Marova annual report",
        page("archive.test/a", "Marova annual report", score=0.4),
        page("investors.marova.test/b", "Marova quarterly report", score=1),
    )


def test_fy_prefix_and_explicit_plan():
    wins(
        "Marova FY2021 investment plan annual report",
        page(
            "archive.test/a", "Marova investment plan annual report FY2021", score=0.3
        ),
        page("investors.marova.test/b", "Marova 2021 annual report", score=1),
    )
    wins(
        "Marova FY2021 annual report",
        page("archive.test/a", "Marova annual report FY2021", score=0.3),
        page("investors.marova.test/b", "Marova annual report FY2020", score=1),
    )


def test_stable_release_beats_old_mirror_and_prereleases():
    winner = page("docs.romel.test/4.10", "Romel 4.10 documentation", score=0.2)
    for host, version in (
        ("mirror", "3.8"),
        ("docs.romel", "5.0.0a2"),
        ("mirror", "6.0-rc1"),
        ("mirror", "5.0beta2"),
    ):
        wins(
            "Romel sorting documentation",
            winner,
            page(
                host + ".test/latest", "Romel sorting documentation " + version, score=1
            ),
        )


def test_stable_mirror_beats_obsolete_original():
    wins(
        "Romel sorting documentation",
        page("mirror.test/4.1", "Romel sorting documentation 4.1", score=0.2),
        page("docs.romel.test/2.1", "Romel sorting documentation 2.1", score=1),
    )


def test_preview_and_staging_copies():
    for prefix in ["ui.preview.", "staging.", "preview-7."]:
        wins(
            "Romel fees",
            page("romel.test/fees", "Romel fees", score=0.3),
            page(prefix + "romel.test/fees", "Romel fees", score=1),
        )


def test_filename_alone_is_not_period():
    item = page(
        "cdn.test/annual-2023.pdf", "2023 Annual Report.pdf", "General discussion"
    )
    assert "Requested year" not in rank([item], "Marova 2023 annual report")[0]["why"]


def test_publication_in_text_contradicts_period():
    early = page(
        "marova.test/2023.pdf",
        "Marova 2023 annual report",
        "Annual Report 2023 Published: February 12th, 2023",
        score=1,
    )
    right = page("cdn.test/2024.pdf", "", "Marova 2023 annual report", score=0.2)
    results = rank([early, right], "Marova 2023 annual report")
    assert results[0]["url"] == right["url"]
    assert "Requested year" not in results[1]["why"]


def test_publication_metadata_contradicts_period():
    item = page("marova.test/annual", "Marova 2023 annual report", date="2023-01-31")
    assert "Requested year" not in rank([item], "Marova 2023 annual report")[0]["why"]


def test_no_per_site_limit():
    rows = [page(f"sub{i}.romel.test/a", f"Romel fees {i}") for i in range(6)]
    others = [page(f"review{i}.test/a", "Romel fees", score=0.2) for i in range(3)]
    results = rank(rows + others, "Romel fees")
    assert [r["url"] for r in results[:6]] == [r["url"] for r in rows]
    assert len(rank(rows, "Romel fees")) == 6


def test_weaker_other_site_cannot_displace_stronger_results():
    strong = [
        page(f"atlas.test/{i}", "Transit fares", score=score)
        for i, score in enumerate((0.9, 0.8, 0.7))
    ]
    weak = page("other.test/fares", "Transit fares", score=0.1)
    results = rank([weak, *reversed(strong)], "Transit fares")
    assert [r["url"] for r in results] == [r["url"] for r in strong + [weak]]
    assert all(a["trust"] > b["trust"] for a, b in zip(results, results[1:]))


def test_language_locale_preserves_translated_alternative():
    translated = page("docs.nuvra.test/pa/guide", "Nuvra usage guide", score=1)
    original = page("docs.nuvra.test/guide", "Nuvra usage guide", score=.6)
    results = rank([translated, original], "Nuvra usage guide")
    assert [r["url"] for r in results] == [original["url"], translated["url"]]


def test_language_script_without_locale():
    english = page("archive.test/a", "Nuvra guide", "Using the command line")
    bengali = page("archive.test/b", "Nuvra \u09ac\u09cd\u09af\u09ac\u09b9\u09be\u09b0",
                   "\u09b8\u09b9\u099c \u09a8\u09bf\u09b0\u09cd\u09a6\u09c7\u09b6\u09bf\u0995\u09be")
    wins("Nuvra", english, bengali)
    wins("\u09b8\u09b9\u099c \u09a8\u09bf\u09b0\u09cd\u09a6\u09c7\u09b6\u09bf\u0995\u09be", bengali, english)


def test_current_language_beats_high_scoring_translation():
    translated = page("docs.lunara.test/pa/4/reference",
                      "Lunara indexing documentation 4.8.1", "Measured indexing", 1)
    current = page("archive.test/4.8/reference", "Lunara indexing documentation", score=.1)
    obsolete = page("docs.lunara.test/2/reference", "Lunara indexing documentation", score=1)
    trace = {}
    results = rank([translated, obsolete, current], "Lunara indexing documentation",
                   "developer", trace=trace)
    assert trace[0]["parts"]["language_mismatch"] == -.30
    assert trace[0]["base"] > trace[2]["base"]
    assert [r["url"] for r in results] == [current["url"], translated["url"], obsolete["url"]]
    assert results[0]["trust"] > results[1]["trust"]


def test_missing_current_language_keeps_translation_above_obsolete():
    translated = page("archive.test/pa/4/reference", "Lunara indexing documentation 4.8.1", score=.1)
    old = page("docs.lunara.test/2/reference", "Lunara indexing documentation", "Measured indexing", 1)
    trace = {}
    result = rank([old, translated], "Lunara indexing documentation", "developer", trace=trace)
    assert trace[0]["group"] == "outdated_or_preview"
    assert trace[1]["group"] == "translated"
    assert result[0]["url"] == translated["url"]
    assert len(result) == 2

"""Put the official annual filing first when a question asks for annual-report figures."""

import re
from datetime import datetime
from urllib.parse import urlsplit

ANNUAL = re.compile(r"\b(?:10-?k|annual report)\b", re.I)
QUARTERLY = re.compile(r"10-?q\b|quarterly|\bq[1-3]\b|[-_/]q[1-3]\b|q[1-3][-_]?fy", re.I)
PERIOD = re.compile(r"\b(January|February|March|April|May|June|July|August|September|"
                    r"October|November|December) (\d{1,2}), (\d{4})\b", re.I)


def filing_order(query, results):
    """Stable reorder. Results are untouched unless the query is about an annual report."""
    if not ANNUAL.search(query) or QUARTERLY.search(query):
        return results
    ends = []
    for month, day, year in PERIOD.findall(query):
        try:
            ends.append(datetime.strptime(f"{month} {day} {year}", "%B %d %Y").strftime("%Y%m%d"))
        except ValueError:
            pass

    years = set(re.findall(r"(?:\bFY ?|\b)(20\d\d)\b", query))

    def tier(result):
        url, title = str(result.url), result.title
        if QUARTERLY.search(url) or QUARTERLY.search(title):
            return 3
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if host == "sec.gov" or host.endswith(".sec.gov"):
            # Filing names usually carry the period end date, e.g. abc-20230930.htm.
            dated = re.findall(r"20\d{6}", parts.path.rsplit("/", 1)[-1])
            if any(end in dated for end in ends):
                return 0
            # The question names a period end, and this filing covers another one.
            if ends and dated:
                return 3
            # A filing dated for another year must not be promoted.
            if dated and years and not any(d[:4] in years for d in dated):
                return 2
            return 1
        return 2

    return sorted(results, key=tier)

"""Extract explicit publication dates from HTML without inferring a date."""

import json
import re
from datetime import date, datetime
from urllib.parse import urldefrag, urljoin

from bs4 import Comment, NavigableString, Tag

PUBLICATION_META = {"article:published_time", "og:published_time", "datepublished"}
PUBLICATION_LABEL = r"(?:first\s+published|originally\s+published|published(?:\s+on)?|publication\s+date|date\s+published)"
LABEL = re.compile(rf"^{PUBLICATION_LABEL}\s*:?\s*$", re.I)
LABELLED_DATE = re.compile(rf"^{PUBLICATION_LABEL}(?:\s*:\s*|\s+)(.+)$", re.I)
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
ISO_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
    r"(?:[Zz]|[+-]\d{2}:?\d{2})?"
)
MONTHS = (
    "January February March April May June July August September October November December"
).split()
MONTH_NUMBER = {
    alias.lower(): number
    for number, month in enumerate(MONTHS, 1)
    for alias in (month, month[:3])
}
MONTH_FIRST = re.compile(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})")
DAY_FIRST = re.compile(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})")


def normalize_date(raw):
    if not isinstance(raw, str):
        return None
    value = " ".join(raw.split())
    try:
        if ISO_DATE.fullmatch(value):
            return date.fromisoformat(value).isoformat()
        if ISO_TIMESTAMP.fullmatch(value):
            return datetime.fromisoformat(value.upper()).date().isoformat()
        month_first = MONTH_FIRST.fullmatch(value)
        day_first = DAY_FIRST.fullmatch(value)
        if month_first:
            month, day, year = month_first.groups()
        elif day_first:
            day, month, year = day_first.groups()
        else:
            return None
        return date(int(year), MONTH_NUMBER[month.lower()], int(day)).isoformat()
    except (ValueError, KeyError):
        return None


def structured_dates(soup, page_url):
    for script in soup.find_all("script", type=re.compile(r"^application/ld\+json$", re.I)):
        try:
            payload = json.loads(script.get_text())
        except (ValueError, RecursionError):
            continue
        pending = [payload]
        while pending:
            entry = pending.pop()
            if isinstance(entry, list):
                pending.extend(entry)
            elif isinstance(entry, dict):
                pending.extend(entry[key] for key in ("@graph", "mainEntity") if key in entry)
                reference = entry.get("url") or entry.get("mainEntityOfPage") or entry.get("@id")
                if isinstance(reference, dict):
                    reference = reference.get("@id") or reference.get("url")
                if isinstance(reference, str):
                    try:
                        target = urldefrag(urljoin(page_url, reference)).url
                    except ValueError:
                        continue
                    if target != urldefrag(page_url).url:
                        continue
                yield entry.get("datePublished")


HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse))"
    r"\s*(?:!important\s*)?(?:;|$)",
    re.I,
)


def hidden_body_node(node):
    for tag in (node, *node.parents):
        if isinstance(tag, Tag) and (
            tag.name in {"script", "style", "template", "noscript"}
            or tag.has_attr("hidden")
            or tag.get("aria-hidden", "").lower() == "true"
            or HIDDEN_STYLE.search(tag.get("style", ""))
        ):
            return True
    return isinstance(node, Comment)


def visible_body_text(tag):
    return " ".join(
        value.strip()
        for value in tag.find_all(string=True)
        if value.strip() and not hidden_body_node(value)
    )


def publication_date(soup, page_url):
    candidates = list(structured_dates(soup, page_url))
    for meta in soup.find_all("meta"):
        if meta.find_parent("head") is None and hidden_body_node(meta):
            continue
        keys = (meta.get("property"), meta.get("name"), meta.get("itemprop"))
        if any(isinstance(key, str) and key.lower() in PUBLICATION_META for key in keys):
            candidates.append(meta.get("content"))

    root = soup.select_one("main,[role=main]") or soup.body or soup
    for time in root.find_all("time"):
        if hidden_body_node(time):
            continue
        previous = time.previous_sibling
        while isinstance(previous, NavigableString) and not previous.strip():
            previous = previous.previous_sibling
        if previous is not None and hidden_body_node(previous):
            previous = None
        label = str(previous) if isinstance(previous, NavigableString) else (
            visible_body_text(previous) if previous else ""
        )
        itemprop = time.get("itemprop", "")
        if "datePublished" in itemprop.split() or LABEL.fullmatch(label.strip()):
            candidates.append(time.get("datetime", visible_body_text(time)))

    for element in root.find_all(["p", "div", "li", "dd", "span"]):
        if element.find(["time", "p", "div", "li", "dd"]):
            continue
        match = LABELLED_DATE.fullmatch(visible_body_text(element))
        if match:
            candidates.append(match[1])

    dates = {normalized for value in candidates if (normalized := normalize_date(value))}
    # Independent, valid publication dates that disagree are ambiguous.
    return next(iter(dates)) if len(dates) == 1 else None

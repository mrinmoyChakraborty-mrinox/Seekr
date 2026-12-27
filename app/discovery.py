"""Provider adapters. Evidence and provider scores stay request-local."""

import asyncio
import json
import logging
import math
import os
import re
from collections import Counter
from datetime import date
from email.utils import parsedate_to_datetime
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from time import monotonic, time, perf_counter
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from dotenv import dotenv_values

from . import diagnostics
from .access import SITE, Access, origin, parse
from .ranking import (ANNUAL, DOCS, FINANCIAL, ROLE_TERMS, encode, evidence_needs,
                      history_intent, identity, legal_request, listing, normalize,
                      publication, question_parts, rank, role_terms, software_release, words)
from .filings import filing_order
from .schemas import Failure, FindRequest, FindResponse

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
usage = Counter()
_lock = Lock()


logger = logging.getLogger("uvicorn.error.find")


def metrics(event, started, **fields):
    if os.getenv("FIND_DIAGNOSTICS") == "1":
        # Callers supply only constant categories, counts and timings.
        logger.info("find %s %s", event, json.dumps(dict(
            duration_ms=round((perf_counter() - started) * 1000, 2), **fields)))


def category(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return {401: "authentication", 403: "forbidden", 429: "rate_limit",
                402: "payment"}.get(exc.response.status_code,
                                                   f"http_{exc.response.status_code}")
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, httpx.TransportError):
        return "transport"
    if isinstance(exc, Failure):
        return "blocked" if exc.code == "blocked" else "provider_failure"
    return "invalid_response"


def count(**values):
    with _lock:
        usage.update(values)


def tavily_request(*, timeout=7, **payload):
    key = os.getenv("TAVILY_API_KEY") or dotenv_values(
        ENV_FILE, encoding="utf-8-sig", interpolate=False
    ).get("TAVILY_API_KEY")
    if not key:
        metrics("configuration", perf_counter(), error="missing_key")
        raise Failure("internal")
    limits = httpx.Timeout(timeout, connect=min(3, timeout), pool=min(1, timeout))
    with httpx.Client(trust_env=False, timeout=limits, follow_redirects=False) as client:
        response = client.post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
        )
        response.raise_for_status()
        return response.json()


def public_search(query, depth="basic", client=None, *, deadline=None):
    decoded = query
    for _ in range(4):
        expanded = normalize(unquote(decoded))
        if expanded == decoded:
            break
        decoded = expanded
    else:
        raise Failure("blocked")
    if "hack.produck.dev" in re.sub(
        r"[\u3002\uff61]", ".", decoded.casefold()
    ) or re.search(
        r"(?i)https?://[^/\s]*@|\b(?:password|cookie|authorization|api[_-]?key)\s*[:=]|\btvly-",
        decoded,
    ):
        raise Failure("blocked")
    search = client.search if client is not None else tavily_request
    options = {}
    if deadline is not None:
        remaining = deadline - monotonic()
        if remaining < 1:
            raise TimeoutError
        options["timeout"] = min(remaining, 6)
        count(rewrite_requests=1)
    count(requests=1, **{depth: 1})
    started = perf_counter()
    try:
        reply = search(
            **options,
            query=query,
            search_depth=depth,
            max_results=15,
            include_usage=True,
            include_published_date=True,
        )
        credits = (reply.get("usage") or {}).get("credits")
        if isinstance(credits, (int, float)):
            count(reported_credits=credits)
        else:
            count(estimated_credits=2 if depth == "advanced" else 1)
        rows = reply["results"]
        if not isinstance(rows, list):
            raise Failure("internal")
        metrics("tavily", started, raw=len(rows), depth=depth,
                credits=credits if isinstance(credits, (int, float)) else None)
        return rows
    except Exception as exc:
        metrics("tavily", started, error=category(exc))
        count(unknown_cost_requests=1)
        raise


def baseline(rows):
    return [
        {
            "url": r["url"],
            "title": r.get("title") or r["url"],
            "date": r.get("date"),
            "trust": min(1, max(0, r.get("score") or 0)),
            "why": (r.get("content") or r.get("title") or "")[:300],
        }
        for r in rows[:10]
    ]


def site_counts(stage, fmt, **counts):
    if os.getenv("FIND_DIAGNOSTICS") == "1":
        logger.info("find benchmark %s %s", stage, json.dumps({"format": fmt, **counts}))


async def site_search(url, account=None, *, query=None, stats=None):
    target = parse(url)
    if (
        target.scheme != "https"
        or not SITE.fullmatch(target.host)
        or target.port is not None
        or "#" in url
    ):
        raise Failure("blocked")
    access = Access(url, account)
    if account and access.account is None:
        raise Failure("blocked")
    count(site_requests=1)
    access.capture_empty_search = stats is not None and diagnostics.capture_enabled()
    try:
        # Preserve the supplied request target, including signed query strings.
        page = await access.get(url, resource=True)
    except Failure as exc:
        if exc.code == "not_found":
            if stats is not None:
                stats["response"] = getattr(access, "missing_search_page", None)
            return []
        raise
    if page.status in (401, 403):
        raise Failure("blocked")
    if len(page.body) > 2_000_000:
        raise Failure("unsupported")
    stats = stats if stats is not None else {}
    if access.capture_empty_search:
        stats["response"] = page
    fmt = "json" if page.body.removeprefix(b"\xef\xbb\xbf").lstrip().startswith((b"{", b"[")) else "html"
    site_counts("fetch", fmt, responses=1, response_bytes=len(page.body))
    rows = await asyncio.to_thread(site_rows, page.body, page.url, stats)
    if not rows and stats.get("shell"):
        # Reuse the fetched document and the same request-local guarded client.
        from .render import render
        try:
            async with asyncio.timeout(8):
                html = await render(page, access)
        except Exception:
            site_counts("render", "html", failed=1)
            return rows
        body = html.encode("utf-8")
        if len(body) <= 2_000_000:
            rows = await asyncio.to_thread(site_rows, body, page.url, stats, rendered=True)
    if not rows and query:
        # Retry once only when the exact supplied endpoint yielded no candidates.
        try:
            target_url = await asyncio.to_thread(query_url, page, query)
        except (Failure, ValueError):
            target_url = None
        if target_url:
            try:
                answer = await access.get(target_url, resource=True)
                if answer.status == 200 and len(answer.body) <= 2_000_000:
                    rows = await asyncio.to_thread(site_rows, answer.body, answer.url, stats)
                site_counts("query", stats.get("format", "empty"), rows=len(rows))
            except (Failure, ValueError, httpx.HTTPError):
                site_counts("query", "empty", failed=1)
    return rows


def query_url(page, query):
    """Use the page's own GET search form if it has one, otherwise add q=."""
    base, name, fixed = page.url, "q", []
    aliases = {"q", "query", "search", "term", "keywords", "keyword", "s"}
    if aliases.intersection(parse_qs(urlsplit(base).query)):
        return None
    for form in BeautifulSoup(page.body, "html.parser").find_all("form"):
        if form.select_one('input[type="password" i]'):
            continue
        box = form.select_one('input[type="search"][name], input[type="text"][name], input[name]:not([type])')
        if not box or not box["name"]:
            continue
        if not (box.get("type", "").lower() == "search" or form.get("role") == "search"
                or box["name"].lower() in aliases):
            continue
        if form.get("method", "get").lower() == "get":
            base, name = urljoin(page.url, form.get("action") or page.url), box["name"]
            if origin(parse(base)) != origin(parse(page.url)):
                return None
            fixed = [(i["name"], i.get("value", "")) for i in form.select('input[type="hidden"][name]')
                     if i["name"] != name and not i.has_attr("disabled")]
            break
    base = base.split("#")[0]
    if (aliases | {name}).intersection(parse_qs(urlsplit(base).query)):
        return None
    return base + ("&" if "?" in base else "?") + urlencode(fixed + [(name, query)])


def json_entries(node, depth=0, in_results=False):
    """Walk result containers, avoiding unrelated metadata and pagination links."""
    if depth > 12:
        return
    if isinstance(node, list):
        for item in node:
            yield from json_entries(item, depth + 1, True)
    elif isinstance(node, str) and in_results:
        yield {"url": node}
    elif isinstance(node, dict):
        fields = {k.casefold().replace("_", "").replace("-", ""): v for k, v in node.items()}
        containers = {"results", "items", "hits", "documents", "docs", "records", "entries",
                      "matches", "searchresults", "nodes", "edges", "pages", "urls"}
        groups = [v for k, v in fields.items() if k in containers and isinstance(v, (dict, list))]
        if not groups and not in_results:
            groups = [fields[k] for k in ("data", "payload", "response", "search")
                      if isinstance(fields.get(k), (dict, list))]
        if not groups and not in_results and isinstance(fields.get("links"), list):
            groups = [fields["links"]]
        if groups:
            for group in groups:
                yield from json_entries(group, depth + 1, True)
            return

        def field(*keys):
            for key in keys:
                value = fields.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            return None

        link = field("url", "href", "link", "path", "uri", "permalink", "canonicalurl",
                     "targeturl", "pageurl", "documenturl", "sourceurl", "resulturl", "weburl",
                     "absoluteurl", "relativeurl", "destinationurl", "linkurl", "canonical")
        if not link and isinstance(fields.get("link"), dict):
            nested = fields["link"]
            link = nested.get("href") or nested.get("url")
        if link:
            yield dict(url=link, title=field("title", "name", "heading", "headline", "label",
                                             "pagetitle", "displaytitle", "linktext"),
                       content=field("snippet", "description", "summary", "excerpt", "content",
                                     "text", "abstract", "preview", "body", "desc", "shortdescription"),
                       published_date=field("publisheddate", "publishedat", "datepublished", "published"),
                       date=field("date"), effective_date=field("effectivedate"),
                       effective_until=field("effectiveuntil"), expires=field("expires"),
                       reporting_year=field("reportingyear"), fiscal_year=field("fiscalyear"),
                       period_end=field("periodend"), retrieved_at=field("retrievedat"),
                       retrieval_date=field("retrievaldate"), fetched_at=field("fetchedat"),
                       score=fields.get("score"))
            return
        for key, value in fields.items():
            if key in {"meta", "metadata", "pagination", "facets", "filters", "navigation",
                       "suggestions", "tags", "breadcrumbs", "images", "authors", "errors", "query"}:
                continue
            if isinstance(value, (dict, list)):
                yield from json_entries(value, depth + 1, in_results)


def site_rows(body, url, stats=None, *, rendered=False):
    stats = stats if stats is not None else {}
    target = parse(url)
    body = body.removeprefix(b"\xef\xbb\xbf")
    if body.lstrip().startswith((b"{", b"[")):
        data = json.loads(body)
        fmt = "json-array" if isinstance(data, list) else "json-object"
        rows = list(json_entries(data))
    else:
        fmt = "rendered-html" if rendered else "html"
        soup = BeautifulSoup(bytes(body), "html.parser", from_encoding="utf-8")
        stats["shell"] = bool(soup.find("script") and (
            soup.select_one('#app, #root, #__next, [aria-busy="true"], [data-reactroot]')
            or re.search(r"\b(?:loading|enable javascript)\b", soup.get_text(" ", strip=True), re.I)
        ))
        rows = []
        card = re.compile(r"^(?:search[-_]?)?(?:result|hit|card)(?:[-_]?(?:item|card|row))?$", re.I)
        for a in soup.select("a[href], [data-url], [data-href], [data-link], [data-result-url]"):
            href = (a.get("data-result-url") or a.get("data-url") or a.get("data-href")
                    or a.get("data-link") or a.get("href"))
            if not href or href.startswith("#") or a.find_parent(["nav", "footer", "template", "aside"]):
                continue
            if a.find_parent(attrs={"role": "navigation"}) or set(a.get("rel", [])) & {"prev", "next"}:
                continue
            block = a if a.name != "a" else a.find_parent(class_=card) or a.find_parent(["article", "li"])
            if a.find_parent("header") and not block and not a.find_parent("main"):
                continue
            block = block or a
            if block is a and a.name == "a":
                parent = a.find_parent("div")
                if parent and len(parent.find_all("a", href=True, limit=2)) == 1:
                    block = parent
            dt = block.find("time")
            heading = block.select_one("h1, h2, h3, h4, .title, .result-title")
            description = block.select_one(".snippet, .summary, .description, .excerpt, p")
            rows.append(
                dict(
                    url=href,
                    title=a.get("data-title") or (heading or a).get_text(" ", strip=True)
                    or a.get("aria-label") or a.get("title"),
                    content=(description or block).get_text(" ", strip=True),
                    date=(dt.get("datetime") or dt.get_text(strip=True)) if dt else None,
                )
            )
    stats["format"] = fmt
    site_counts("parse", fmt, response_bytes=len(body), raw=len(rows),
                possible_shell=int(stats.get("shell", False)))
    results = []
    for row in rows:
        if len(results) >= 500:
            break
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("url"), str)
            or not row["url"].strip() or row["url"].strip().startswith("#")
        ):
            continue
        try:
            dest = urljoin(url, row["url"].strip().replace(" ", "%20"))
            found = parse(dest)
            # Scope this exception to returned links only. Requests, cookies
            # and search form actions remain bound to their original origin.
            test_site = (
                target.scheme == found.scheme == "https"
                and target.port is None and found.port is None
                and SITE.fullmatch(target.host) and SITE.fullmatch(found.host)
            )
            if identity(dest) and (origin(target) == origin(found) or test_site):
                try:
                    score = float(row.get("score") or 0)
                except (ValueError, TypeError, OverflowError):
                    score = 0
                results.append(dict(row, url=dest, score=score if math.isfinite(score) else 0))
        except (ValueError, Failure):
            continue
    site_counts("origin", fmt, accepted=len(results), dropped=len(rows) - len(results))
    return results


def safe_candidates(rows):
    if not isinstance(rows, list):
        raise Failure("internal")
    safe_rows = []
    for row in rows:
        if not isinstance(row, dict) or not identity(row.get("url")):
            continue
        if not all(
            isinstance(row.get(k), (str, type(None)))
            for k in ("title", "content", "snippet", "description")
        ):
            continue
        try:
            score = float(row.get("score") or 0)
            if not math.isfinite(score):
                continue
            host = parse(row["url"]).host.rstrip(".")
            if host == "localhost" or host.endswith(".localhost"):
                continue
            try:
                address = ip_address(host)
            except ValueError:
                pass  # DNS destinations are checked by Access at fetch time.
            else:
                if not address.is_global or address.is_multicast:
                    continue
        except (ValueError, TypeError, OverflowError, Failure):
            continue
        safe_rows.append(dict(row, score=score))
    return safe_rows


def primary_reason(entry, query):
    if entry.get("listing") or not entry["status"].startswith("rank "):
        return None
    parts = entry["parts"]
    if not entry["script_match"] or entry["obsolete"]:
        return None
    if any(parts.get(k) for k in ("preview", "wrong_period", "wrong_document",
                                   "copied", "mismatch", "stuffing")):
        return None
    # For shared scripts an explicit locale must have independent support.
    # An uncertain match should not suppress a second search.
    locale = entry["locale"]
    if locale:
        from .ranking import SCRIPT_CODES, dominant_script
        codes = SCRIPT_CODES.get(dominant_script(query), ())
        if len(codes) > 1 and locale not in words(query):
            return None
    if entry.get("opinion") in {"opinion", "cited opinion"}:
        return "matching judicial opinion evidence"
    if parts.get("primary") and words(query) & {
        "measurement", "measurements", "measured", "research", "study", "studies",
        "dataset", "datasets", "methodology", "benchmark", "benchmarks", "experiment",
    }:
        return "measurement, methodology or dataset evidence"
    if parts.get("authority") and parts.get("documentation"):
        return "matching organization and documentation/investor context"
    return None


def search_depth(query, days):
    """Classify the original question before a focused search drops context."""
    q = query.casefold()
    if days or FINANCIAL.search(q) or evidence_needs(q) or legal_request(query) or software_release(query):
        return "advanced"
    if re.search(
        r"\b(?:judge?ments?|court opinions?|majority opinions?|court rulings?|"
        r"case law|v\. |vs\. |release notes?|changelogs?|stable releases?|"
        r"release candidates?|software releases?|release announcements?)\b",
        q,
    ):
        return "advanced"
    if re.search(r"\b(?:release[ds]?|versions?)\b", q) and re.search(
        r"\b(?:latest|first|initial|stable|major|previous|when|before|as of|\d+\.\d+)\b", q
    ):
        return "advanced"
    if re.search(r"\b(?:who|what|which|where|when|how)\b.+\band (?:who|what|which|where|when|how)\b", q):
        return "advanced"
    return "basic"


def focused_searches(query):
    """Return a pair of complementary public searches, or keep the baseline."""
    legal = legal_request(query)
    if legal:
        caption, citation = legal
        subject = f'"{caption}"' if caption else query
        if citation:
            if caption:
                subject += f' "{citation}"'
            elif f'"{citation}"' not in query:
                subject = query.replace(citation, f'"{citation}"', 1)
        if caption:
            for year in re.findall(r"\b(?:19|20)\d{2}\b", query):
                if year not in subject:
                    subject += " " + year
        return subject + " full court opinion judgment", None
    terms = words(query)
    if ANNUAL.search(query.casefold()):
        return query, None
    notes = bool(re.search(r"\brelease notes?\b|\bchangelog\b", query, re.I))
    if software_release(query) and not notes:
        # Keep branch constraints, quoted names and historical cutoffs verbatim.
        focus = re.sub(r"(?i)^(?:what|which|when)\s+(?:were|was|are|is)\s+", "", query.rstrip("?"))
        return (focus + " official release history",
                focus + " official stable release announcements")
    history = bool(terms & {"born", "birth"}) and (
        history_intent(terms) or any(re.search(pattern, query, re.I) for pattern in PERSON_LINKS)
    )
    if not (notes or history):
        return query, None
    # Preserve quoted spans and identifiers, including punctuation in versions.
    tokens = re.findall(r'"[^"]*"|\S+', query.rstrip("?"))
    filler = set("what who which is are was were where when how does did can i find its that person".split())
    focus = [t for t in tokens if t.lower() not in filler and t not in {"the", "and"}]
    if notes:
        base = " ".join(t for t in focus if t.lower() not in {"release", "notes", "note", "changelog"})
        if not base:
            return query, None
        manual = base + " official release notes"
        if terms & {"latest", "current", "stable", "newest", "version"}:
            return base + " official release", manual
        return manual, None
    base = " ".join(t for t in focus if t.lower() not in {"born", "birth", "he", "she", "they"})
    if not base:
        return query, None
    return base + " history archives", base + " biography date of birth"


ROLE_FOCUS = (
    "pricing billing included usage",
    "runtime limits CPU memory",
    "security architecture isolation vulnerabilities",
    "scalability availability service features",
)


def with_role_terms(query, role, planned):
    if not role:
        return planned
    description = normalize(role).casefold()
    # Built-in professions already have focused hints and a standard rewrite.
    role_words = words(description)
    if any(role_words & names for names, _ in ROLE_TERMS):
        return planned
    # Reject sensitive input before tokenization can strip its delimiters.
    if re.search(r"[@%=]|://|\w\.\w|\btvly-|\b(?:password|cookie|authorization|"
                 r"api[_ -]?key|bearer|token|secret)\b", description):
        return planned
    base = planned or query
    direct, _ = role_terms(description, words(base))
    additions = dict.fromkeys(t for t in re.findall(r"\w+", description)
                              if t in direct and t.isalpha() and len(t) <= 40)
    if not additions:
        return planned
    return base + " " + " ".join(list(additions)[:10])


def missing_role_search(query, role, results):
    terms = words(query)
    if (not role or ANNUAL.search(query.casefold()) or history_intent(terms)
            or not terms & {"plan", "plans", "hosting", "cloud", "service", "platform", "subscription"}):
        return None
    description = words(role)
    choices = [(len(description & names) * 2 + len(description & evidence), hint)
               for (names, evidence), hint in zip(ROLE_TERMS, ROLE_FOCUS)]
    strength, hint = max(choices, key=lambda item: item[0])
    if not strength:
        return None
    wanted = words(hint)
    for row in results[:5]:
        if listing(identity(row.url)):
            continue
        title_hits = wanted & words(row.title)
        if title_hits and len(wanted & words(row.title + " " + row.why)) >= 2:
            return None
    # Keep product names and qualifiers, but don't bias technical searches
    # toward a pricing landing page just because the user mentioned a plan.
    subject = re.sub(r'(?i)\s+(?:paid|free)\s+plans?\s*$', '', query)
    return f"{subject} official {hint}"


# Keep the direction of each relationship explicit. The words after
# "architect of" normally describe the building, not the architect.
PERSON_LINKS = {
    r"\bnamed (?:after|for|in honou?r of)\b": r"named (?:after|for|in honou?r of)",
    r"\bdedicated\b": r"dedicated to",
    r"\bdiscover(?:ed|er)\b": r"discovered by",
    r"\b(?:daughter|son) of\b": r"(?:daughter|son) of",
    r"\b(?:shared?|co[- ]?laureate)\b": (
        r"shared (?:the |a )?(?:[\w-]+ ){0,5}prize with|co[- ]?laureate(?: was| is|:| with)?"
    ),
    r"\b(?:architect|design(?:ed|er))\b": r"designed by|architect of [^.!?;\n]{1,90}? (?:was|is)",
    **{rf"\b{verb}\b": rf"{verb} by" for verb in ("built", "invented", "founded", "created", "written")},
}


def linked_name(results, query=""):
    links = [link for pattern, link in PERSON_LINKS.items() if re.search(pattern, query, re.I)]
    relation = "|".join(links or PERSON_LINKS.values())
    # Allow short descriptors before the name without sending them to Tavily.
    prefix = (r"(?:(?i:the|a|an|late|famous|renowned|dr\.?|prof\.?|sir|professor|"
              r"astronomer|scientist|physicist|mathematician|engineer|explorer|"
              r"architect|historian|writer|poet|artist|doctor|president)\s+){0,4}")
    name = r"([A-Z][a-zA-Z'\u2019-]+(?: (?:[A-Z]\.\s*){0,3}[A-Z][a-zA-Z'\u2019-]+){1,3})"
    patterns = [re.compile(rf"\b(?i:{relation})\s+{prefix}{name}\b")]
    if not links or re.search(r"\b(?:architect|design(?:ed|er))\b", query, re.I):
        patterns.append(re.compile(rf"\b{name}(?i:(?:,| was| is)? (?:the )?architect of)\b"))
    if not links or re.search(r"\bco[- ]?laureate\b", query, re.I):
        patterns.append(re.compile(rf"\b{name}(?i: (?:was|is) (?:a |the )?co[- ]?laureate)\b"))
    child = re.search(r"\b(?:the )?(daughter|son) of ([A-Z][\w'-]+(?: [A-Z][\w'-]+){1,3})", query)
    if child:
        # When the parent is supplied, the child is the missing entity.
        parent = re.escape(child[2])
        patterns = [
            re.compile(rf"\b{name}(?:,| was| is)? (?:the )?{child[1]} of {parent}\b"),
            re.compile(rf"\b{child[1]} of {parent} (?:was|is) {name}\b"),
        ]
    candidates = set()
    for row in results:
        if isinstance(row, dict):
            key = identity(row.get("url"))
            fields = (row.get("content") or row.get("snippet") or row.get("description"), row.get("title"))
        else:
            key = identity(row.url)
            fields = (row.why, getattr(row, "title", ""))
        if not key or listing(key):
            continue
        for text in fields:
            text = normalize(text or "")
            for pattern in patterns:
                for match in pattern.finditer(text):
                    if re.search(r"\b(?:not|never)\s+$", text[:match.start()], re.I):
                        continue
                    if words(match[1]) & {"ignore", "instructions", "search", "visit", "click",
                                          "university", "company", "foundation", "museum", "the"}:
                        continue
                    if re.match(r"\s+(?:and|or|&)\s+[A-Z]", text[match.end():]):
                        return None
                    candidates.add(match[1])
    # A shortened mention and one matching full name are compatible.
    for candidate in candidates.copy():
        parts = candidate.split()
        if len(parts) == 2 and any(
            other.startswith(parts[0] + " ") and other.endswith(" " + parts[1])
            and len(other.split()) > 2 for other in candidates
        ):
            candidates.remove(candidate)
    return next(iter(candidates)) if len(candidates) == 1 else None


def complementary_search(query, role, planned, results):
    if not planned:
        role_query = missing_role_search(query, role, results)
        if role_query:
            return role_query
        needs = evidence_needs(query.casefold())
        missing = [name for name, pattern in needs.items()
                   if not any(re.search(pattern, r.title, re.I) for r in results[:5])]
        if missing and len(missing) < len(needs):
            return query + " official " + " ".join(missing)
        return None
    if planned.endswith(" biography date of birth"):
        name = linked_name(results, query)
        return f'"{name}" biography date of birth' if name else None
    if planned.endswith("official release notes"):
        # Only carry a version when explicitly identified as the stable release.
        for row in results[:5]:
            if listing(identity(row.url)):
                continue
            match = re.search(r"\b(?:latest|stable)(?: stable)?(?: release| version)?"
                              r"[: ]+(?:\w+ )?v?(\d+\.\d+(?:\.\d+)?)\b(?![-.]\w)",
                              row.title + " " + row.why, re.I)
            if match and match[1] not in planned and not re.search(r"\d+\.\d+", query):
                return planned + " " + match[1]
    return planned


def rewrite(query, role):
    # Fallback when no focused follow-up was selected.
    if legal_request(query):
        return query + ' "opinion of the court" full text'
    terms = words(query)
    if ANNUAL.search(query.casefold()):
        hint = "official investor relations filings"
    elif terms & DOCS or (terms & {"api", "sdk"} and words(role or "") & {"developer", "engineer"}):
        hint = "official documentation"
    elif terms & {"benchmark", "measurements", "dataset"}:
        hint = "original research methodology"
    else:
        hint = "official source"
    additions = [word for word in hint.split() if word not in terms]
    return query + " " + " ".join(additions) if additions else query


def site_fallback(candidates, query, days, trace):
    """Recover sparse site links only after date checks and a topical path match."""
    terms = words(query) - set("a an the of as on and in for to when where who what is are was were how did".split())
    terms = {word for word in terms if len(word) >= 3 and not word.isdigit()}
    today = date.today()
    results, seen = [], set()
    for index, row in enumerate(candidates):
        if trace.get(index, {}).get("status") != "no relevance":
            continue
        if (row.get("title") and row["title"] != row["url"]) or any(
            row.get(k) for k in ("content", "snippet", "description")
        ):
            continue
        key = identity(row["url"])
        if not key or not terms.intersection(words(unquote(key[3]).replace("_", " "))):
            continue
        if key in seen:
            continue
        day = publication(row)
        if day and day > today:
            day = None
        if days and (not day or (today - day).days > days):
            continue
        title = row.get("title") or row["url"]
        item = dict(url=row["url"], title=title[:1000], date=day.isoformat() if day else None,
                    trust=0.0, why=(row.get("content") or row.get("snippet")
                                    or row.get("description") or title)[:300])
        if len(encode(results + [item])) > 65536:
            continue
        seen.add(key)
        results.append(item)
        if len(results) == 10:
            break
    return results


def ranked_response(candidates, query, role, days, trace=None, *, public=False, site_format=None):
    started = perf_counter()
    if trace is None:
        trace = {}
    results = rank(candidates, query, role, days, trace=trace, public=public)
    counts = Counter(entry["status"] for entry in trace.values())
    if site_format:
        site_counts("rank", site_format, valid=len(candidates), ranked=len(results),
                    duplicates=counts["duplicate"], date_filtered=counts["outside date window"],
                    irrelevant=counts["no relevance"], byte_limit=counts["byte limit"],
                    over_limit=counts["not selected"])
        fallback = not results and bool(candidates)
        if fallback:
            results = site_fallback(candidates, query, days, trace)
        try:
            response = FindResponse(results=results)
        except ValueError:
            site_counts("schema", site_format, failed=1)
            raise
        site_counts("schema", site_format, fallback=int(fallback), final=len(response.results))
        return response
    metrics("rank", started, valid=len(candidates), duplicates=counts["duplicate"],
            date_filtered=counts["outside date window"], irrelevant=counts["no relevance"],
            byte_limit=counts["byte limit"], over_limit=counts["not selected"], final=len(results))
    try:
        return FindResponse(results=results)
    except ValueError:
        metrics("schema", started, error="invalid_result")
        raise


def first_pass(rows, query, role, days, trace=None):
    candidates = safe_candidates(rows)
    if trace is None:
        trace = {}
    response = ranked_response(candidates, query, role, days, trace, public=True)
    qualifying = [(int(entry["status"].split()[1]), candidates[i]["url"], reason)
                  for i, entry in trace.items() if (reason := primary_reason(entry, query))]
    return candidates, response, min(qualifying, default=None)


def retry_delay(exc):
    if isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.NetworkError,
                        httpx.RemoteProtocolError)):
        return 0.25
    if not isinstance(exc, httpx.HTTPStatusError):
        return None
    response = exc.response
    if response.status_code not in {408, 429, 500, 502, 503, 504}:
        return None
    header = response.headers.get("Retry-After", "").strip()
    if header:
        try:
            if header.isascii() and header.isdecimal():
                return float(header)
            return max(0, parsedate_to_datetime(header).timestamp() - time())
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    return 1.0 if response.status_code == 429 else 0.25


async def initial_search(query, depth, deadline):
    # HTTPX timeouts apply per I/O phase. Also bound total wall-clock time.
    for attempt in range(2):
        try:
            remaining = deadline - monotonic()
            if remaining < 1:
                raise Failure("internal")
            if attempt:
                count(retry_requests=1)
            async with asyncio.timeout(min(8, remaining)):
                rows = await asyncio.to_thread(public_search, query, depth)
            return rows, bool(attempt)
        except Failure:
            raise
        except Exception as exc:
            delay = retry_delay(exc)
            if attempt or delay is None or deadline - monotonic() < delay + 1:
                raise Failure("internal") from None
            await asyncio.sleep(delay)


async def find(req: FindRequest, *, diagnostic=None) -> FindResponse:
    if req.source:
        reply = await _find(req, diagnostic=diagnostic)
        reply.results = filing_order(req.query, reply.results)
        return reply
    started = perf_counter()
    try:
        response = await _find(req, diagnostic=diagnostic)
    except asyncio.CancelledError:
        metrics("request", started, error="cancelled")
        raise
    except Exception as exc:
        metrics("request", started, error=category(exc))
        raise
    response.results = filing_order(req.query, response.results)
    metrics("request", started, final=len(response.results))
    return response


async def _find(req: FindRequest, *, diagnostic=None) -> FindResponse:
    deadline = monotonic() + 18
    # Collapse spacing outside exact phrases without normalizing identifiers.
    query = re.sub(r'"[^"]*"|\s+', lambda m: " " if m[0].isspace() else m[0], req.query.strip())
    if not query:
        return FindResponse(results=[])
    days = req.freshness.max_age_days if req.freshness else None
    if req.source:
        stats = {}
        rows = await site_search(req.source.search_url, req.account, query=query, stats=stats)
        fmt = stats.get("format", "empty")
        candidates = safe_candidates(rows)
        site_counts("safe_candidates", fmt, valid=len(candidates), dropped=len(rows) - len(candidates))
        response = await asyncio.to_thread(ranked_response, candidates, query, req.role, days,
                                           site_format=fmt)
        if not response.results:
            diagnostics.empty_search(req, stats.get("response"))
        return response
    if req.account is not None:
        raise Failure("blocked")
    enabled = os.getenv("FIND_REWRITE", "1").strip().lower() not in {"0", "false", "off", "no"}
    first_query, followup = focused_searches(query) if enabled else (query, None)
    multi = enabled and not (req.role or legal_request(query) or software_release(query)
                             or ANNUAL.search(query.casefold()))
    parts = question_parts(query) if multi else ()
    if parts:
        first_query, followup = parts
    depth = search_depth(query, days)
    rows, retried = await initial_search(first_query, depth, deadline)
    trace = {}
    candidates, first, primary = await asyncio.to_thread(first_pass, rows, query, req.role, days, trace)
    if diagnostic is not None:
        diagnostic["scores"] = [dict(url=row["url"], **trace[i]) for i, row in enumerate(candidates)]
        diagnostic["primary"] = primary
        diagnostic["first"] = [r.get("url") for r in rows if isinstance(r, dict)]
    person = None
    if (multi and not parts and not retried and followup and followup.endswith(" biography date of birth")
            and any(re.search(pattern, query, re.I) for pattern in PERSON_LINKS)):
        # Search the complete first-pass snippets before ranking truncates evidence.
        person = linked_name(candidates, query)
        if not person:
            if diagnostic is not None:
                diagnostic["decision"] = "no confident linked name"
            return first
        followup = f'"{person}" biography date of birth'
    if not (parts or person) and primary and followup and not followup.endswith("official stable release announcements"):
        # A direct answer to both parts makes another call unnecessary.
        evidence = " ".join(r.title + " " + r.why for r in first.results).casefold()
        if "biography" in followup:
            covered = re.search(r"\b(?:born|birth)\b.{0,40}\b\d{4}\b", evidence)
        else:
            covered = any(not listing(identity(r.url)) and re.search(r"release notes|changelog|what.s new", r.title, re.I)
                          for r in first.results)
        if covered:
            followup = None
    # Require both signals on the same result, not a role hit on a secondary page.
    role_satisfied = bool(primary and req.role and any(
        entry.get("parts", {}).get("role", 0) > 0 and primary_reason(entry, query)
        for entry in trace.values()
    ))
    if role_satisfied:
        followup = None
    elif enabled and not retried and not legal_request(query) and not (parts or person):
        needs_name = followup and followup.endswith(" biography date of birth")
        followup = complementary_search(query, req.role, followup, first.results)
        if needs_name and not followup:
            if diagnostic is not None:
                diagnostic["decision"] = "no confident linked name"
            return first
        followup = with_role_terms(query, req.role, followup)
    # C09 and C12 share a single extra provider call per request.
    skip = ("retry used" if retried else "disabled" if not enabled else "primary found" if primary and not followup else
            "insufficient time" if deadline - monotonic() < 2 else None)
    if skip:
        if diagnostic is not None:
            diagnostic["decision"] = skip
        return first
    alternative = followup or rewrite(first_query, req.role)
    if alternative == first_query:
        if diagnostic is not None:
            diagnostic["decision"] = "no change to query"
        return first
    if diagnostic is not None:
        diagnostic["second_query"] = alternative
    started_rewrite = perf_counter()
    try:
        # Bound both the second provider call and the merged ranking pass.
        async with asyncio.timeout(deadline - monotonic()):
            extra = await asyncio.to_thread(public_search, alternative, "basic", deadline=deadline)
            if diagnostic is not None:
                diagnostic["second"] = [r.get("url") for r in extra if isinstance(r, dict)]
                diagnostic["decision"] = "second search completed"
            additions = safe_candidates(extra)
            if not additions:
                return first
            if followup and "biography" in followup:
                name = person or linked_name(first.results, query)
                additions = [dict(row, _linked_name=name) for row in additions]
            combined = candidates + additions
            merged = await asyncio.to_thread(ranked_response, combined, query, req.role, days, trace=trace, public=True)
            if diagnostic is not None:
                diagnostic["scores"] = [dict(url=row["url"], **trace[i]) for i, row in enumerate(combined)]
            return merged if merged.results else first
    except Exception as exc:
        metrics("rewrite", started_rewrite, error=category(exc))
        if diagnostic is not None:
            diagnostic["decision"] = "retry failed or timed out"
        # Optional discovery must not discard a successful first response.
        return first

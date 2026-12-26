"""Provider adapters. Evidence and provider scores stay request-local."""

import asyncio
import json
import logging
import math
import os
import re
from collections import Counter
from email.utils import parsedate_to_datetime
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from time import monotonic, time, perf_counter
from urllib.parse import unquote, urljoin

import httpx
from bs4 import BeautifulSoup
from dotenv import dotenv_values

from .access import SITE, Access, origin, parse
from .ranking import ANNUAL, DOCS, ROLE_TERMS, evidence_needs, history_intent, identity, listing, normalize, rank, role_terms, words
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


async def site_search(url, account=None):
    started = perf_counter()
    try:
        rows = await _site_search(url, account)
    except Exception as exc:
        metrics("benchmark", started, error=category(exc))
        raise
    metrics("benchmark", started, same_origin=len(rows))
    return rows


async def _site_search(url, account):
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
    try:
        # Preserve the supplied request target, including signed query strings.
        page = await access.get(url, resource=True)
    except Failure as exc:
        if exc.code == "not_found":
            return []
        raise
    if page.status in (401, 403):
        raise Failure("blocked")
    if len(page.body) > 2_000_000:
        raise Failure("unsupported")
    return await asyncio.to_thread(site_rows, page.body, page.url)


def site_rows(body, url):
    started = perf_counter()
    target = parse(url)
    body = body.removeprefix(b"\xef\xbb\xbf")
    if body.lstrip().startswith((b"{", b"[")):
        data = json.loads(body)
        rows = data if isinstance(data, list) else data.get("results", [])
    else:
        soup = BeautifulSoup(bytes(body), "html.parser", from_encoding="utf-8")
        rows = []
        for a in soup.select("a[href]"):
            if a["href"].startswith("#") or a.find_parent(["nav", "footer"]):
                continue
            if a.find_parent("header") and not a.find_parent(["article", "li", "main"]):
                continue
            block = a.find_parent(["article", "li"]) or a.find_parent(
                class_=re.compile(r"^(?:search[-_])?result(?:[-_]item)?$", re.I)
            ) or a
            if block is a:
                parent = a.find_parent("div")
                if parent and len(parent.find_all("a", href=True, limit=2)) == 1:
                    block = parent
            dt = block.find("time")
            rows.append(
                dict(
                    url=a["href"],
                    title=a.get_text(" ", strip=True),
                    content=block.get_text(" ", strip=True),
                    date=(dt.get("datetime") or dt.get_text(strip=True)) if dt else None,
                )
            )
    if not isinstance(rows, list):
        raise Failure("internal")
    metrics("parse", started, raw=len(rows))
    results = []
    for row in rows[:500]:
        if isinstance(row, dict) and "url" not in row:
            row = dict(row, url=row.get("href") or row.get("link"))
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("url"), str)
            or not row["url"].strip() or row["url"].strip().startswith("#")
        ):
            continue
        try:
            dest = urljoin(url, row["url"].strip())
            if identity(dest) and origin(target) == origin(parse(dest)):
                results.append(dict(row, url=dest))
        except (ValueError, Failure):
            continue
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
    if parts.get("primary") and words(query) & {
        "measurement", "measurements", "measured", "research", "study", "studies",
        "dataset", "datasets", "methodology", "benchmark", "benchmarks", "experiment",
    }:
        return "measurement, methodology or dataset evidence"
    if parts.get("authority") and parts.get("documentation"):
        return "matching organization and documentation/investor context"
    return None


def focused_searches(query):
    """Return a pair of complementary public searches, or keep the baseline."""
    terms = words(query)
    if ANNUAL.search(query.casefold()):
        return query, None
    notes = bool(re.search(r"\brelease notes?\b|\bchangelog\b", query, re.I))
    history = history_intent(terms) and bool(terms & {"born", "birth"})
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
    base = " ".join(t for t in focus if t.lower() not in {"born", "birth"})
    if not base:
        return query, None
    return base + " history archives", base + " biography date of birth"


ROLE_FOCUS = (
    "pricing billing included usage",
    "runtime limits CPU memory",
    "security architecture isolation vulnerabilities",
    "scalability availability service features",
)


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


def linked_name(results):
    # Only reuse a short name explicitly tied to a relationship. Never copy
    # commands, arbitrary snippet text, or URLs into a provider request.
    name = r"([A-Z][a-zA-Z'\u2019-]+(?: [A-Z][a-zA-Z'\u2019-]+){1,3})"
    relation = r"(?i:designed|built|invented|founded|created|written)"
    for row in results[:5]:
        if listing(identity(row.url)):
            continue
        text = row.why
        match = re.search(r"\b" + relation + r" by " + name + r"\b", text)
        if match and not words(match[1]) & {"ignore", "instructions", "search", "visit", "click"}:
            return match[1]
    return None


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
    if "biography" in planned:
        name = linked_name(results)
        if name:
            return f'"{name}" biography date of birth ' + planned.split(" biography")[0]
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
    # Append fixed intent hints only. Never interpolate user-supplied role text.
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


def ranked_response(candidates, query, role, days, trace=None, *, public=False):
    started = perf_counter()
    if trace is None:
        trace = {}
    results = rank(candidates, query, role, days, trace=trace, public=public)
    counts = Counter(entry["status"] for entry in trace.values())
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


def result_reason(row, wanted, audience):
    snippet = re.sub(
        r"^(?:(?:Exact match|Role match|Requested year|Requested version|Check status|Commercial or copied)\. )+",
        "", row.why,
    )
    title = normalize(row.title) if row.title != row.url else ""
    snippet = normalize(snippet) if snippet != row.url else ""
    parts = re.split(r"(?<=[.!?])\s+|\n+", snippet)
    def relevance(part):
        terms = words(part)
        return (len(terms & wanted), len(terms & audience))

    excerpt = max(parts, key=relevance)
    terms = words(title + " " + snippet)
    reasons = []
    for phrase in ("annual report", "balance sheet", "release notes", "route map",
                   "technical documentation", "financial statements", "test results"):
        if words(phrase) <= wanted and any(phrase in s.casefold() for s in (title, snippet)):
            reasons.append(f"Mentions {phrase}.")
            wanted = wanted - words(phrase)
            break
    matches = sorted(terms & wanted, key=lambda t: (not t.isdigit(), -len(t), t))
    if matches:
        reasons.append("Matches " + ", ".join(matches[:4]) + ".")
    role_hits = sorted(terms & audience)
    if role_hits:
        reasons.append("Role-related terms include " + " and ".join(role_hits[:2]) + ".")
    if row.date and str(row.date)[:4] in wanted:
        reasons.append(f"Result dated {row.date}.")
    if excerpt and excerpt != title:
        evidence = "Excerpt - " + excerpt
    elif title:
        evidence = "Title - " + title
    else:
        return row.url[:300]
    # Reserve room for evidence even when matched terms are unusually long.
    prefix = " ".join(reasons)
    if len(prefix) > 180:
        prefix = prefix[:179].rstrip() + "…"
    reason = f"{prefix} {evidence}".strip()
    return reason if len(reason) <= 300 else reason[:299].rstrip() + "…"


async def find(req: FindRequest, *, diagnostic=None) -> FindResponse:
    started = perf_counter()
    try:
        response = await _find(req, diagnostic=diagnostic)
    except asyncio.CancelledError:
        metrics("request", started, error="cancelled")
        raise
    except Exception as exc:
        metrics("request", started, error=category(exc))
        raise
    metrics("request", started, final=len(response.results))
    # Follow-up searches consume the original snippets. Format only the final response.
    terms = words(req.query)
    wanted = terms - set("a an the and or in of on to for from with is are was were what when who where how its that".split())
    audience = role_terms(req.role, terms)[1]
    results = [row.model_copy(update={"why": result_reason(row, wanted, audience)})
               for row in response.results]
    formatted = response.model_copy(update={"results": results})
    return formatted if len(formatted.model_dump_json().encode()) <= 65536 else response


async def _find(req: FindRequest, *, diagnostic=None) -> FindResponse:
    deadline = monotonic() + 18
    # Collapse spacing outside exact phrases without normalizing identifiers.
    query = re.sub(r'"[^"]*"|\s+', lambda m: " " if m[0].isspace() else m[0], req.query.strip())
    if not query:
        return FindResponse(results=[])
    days = req.freshness.max_age_days if req.freshness else None
    if req.source:
        rows = await site_search(req.source.search_url, req.account)
        return await asyncio.to_thread(ranked_response, safe_candidates(rows), query, req.role, days)
    if req.account is not None:
        raise Failure("blocked")
    enabled = os.getenv("FIND_REWRITE", "1").strip().lower() not in {"0", "false", "off", "no"}
    first_query, followup = focused_searches(query) if enabled else (query, None)
    depth = "advanced" if days else "basic"
    rows, retried = await initial_search(first_query, depth, deadline)
    trace = {} if diagnostic is not None else None
    candidates, first, primary = await asyncio.to_thread(first_pass, rows, query, req.role, days, trace)
    if diagnostic is not None:
        diagnostic["scores"] = [dict(url=row["url"], **trace[i]) for i, row in enumerate(candidates)]
        diagnostic["primary"] = primary
        diagnostic["first"] = [r.get("url") for r in rows if isinstance(r, dict)]
    if primary and followup:
        # A direct answer to both parts makes another call unnecessary.
        evidence = " ".join(r.title + " " + r.why for r in first.results).casefold()
        if "biography" in followup:
            covered = re.search(r"\b(?:born|birth)\b.{0,40}\b\d{4}\b", evidence)
        else:
            covered = any(not listing(identity(r.url)) and re.search(r"release notes|changelog|what.s new", r.title, re.I)
                          for r in first.results)
        if covered:
            followup = None
    if enabled and not retried:
        followup = complementary_search(query, req.role, followup, first.results)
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
                name = linked_name(first.results)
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

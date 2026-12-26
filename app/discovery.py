"""Provider adapters. Evidence and provider scores stay request-local."""

import asyncio
import json
import os
import re
from collections import Counter
from pathlib import Path
from threading import Lock
from urllib.parse import unquote, urljoin

import httpx
from bs4 import BeautifulSoup
from dotenv import dotenv_values

from .access import SITE, Access, origin, parse
from .ranking import identity, normalize, rank
from .schemas import Failure, FindRequest, FindResponse

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
usage = Counter()
_lock = Lock()


def count(**values):
    with _lock:
        usage.update(values)


def tavily_request(**payload):
    key = os.getenv("TAVILY_API_KEY") or dotenv_values(
        ENV_FILE, encoding="utf-8-sig", interpolate=False
    ).get("TAVILY_API_KEY")
    if not key:
        raise Failure("internal")
    with httpx.Client(trust_env=False, timeout=15, follow_redirects=False) as client:
        response = client.post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
        )
        response.raise_for_status()
        return response.json()


def public_search(query, depth="basic", client=None):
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
    count(requests=1, **{depth: 1})
    try:
        reply = search(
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
        return reply["results"]
    except Exception:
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
    target = parse(url)
    if body.lstrip().startswith((b"{", b"[")):
        data = json.loads(body)
        rows = data if isinstance(data, list) else data.get("results", [])
    else:
        soup = BeautifulSoup(bytes(body), "html.parser")
        rows = []
        for a in soup.select("a[href]"):
            if a["href"].startswith("#") or a.find_parent(["nav", "footer", "header"]):
                continue
            block = a.find_parent(["article", "li"]) or a
            dt = block.find("time")
            rows.append(
                dict(
                    url=a["href"],
                    title=a.get_text(" ", strip=True),
                    content=block.get_text(" ", strip=True),
                    date=dt.get("datetime") if dt else None,
                )
            )
    results = []
    for row in rows[:500]:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("url"), str)
            or not row["url"]
        ):
            continue
        try:
            dest = urljoin(url, row["url"])
            if identity(dest) and origin(target) == origin(parse(dest)):
                results.append(dict(row, url=dest))
        except (ValueError, Failure):
            continue
    return results


async def find(req: FindRequest) -> FindResponse:
    query = normalize(req.query)
    if not query:
        return FindResponse(results=[])
    days = req.freshness.max_age_days if req.freshness else None
    if req.source:
        rows = await site_search(req.source.search_url, req.account)
    else:
        # Do not expose account-scoped requests to an external provider.
        if req.account is not None:
            raise Failure("blocked")
        depth = (
            "advanced" if days or len(query.split()) >= 9 or '"' in query else "basic"
        )
        rows = await asyncio.to_thread(public_search, query, depth)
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
            parse(row["url"])
        except (ValueError, TypeError, OverflowError, Failure):
            continue
        safe_rows.append(dict(row, score=score))
    results = await asyncio.to_thread(rank, safe_rows, query, req.role, days)
    return FindResponse(results=results)

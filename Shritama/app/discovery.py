"""Provider adapters. Evidence and provider scores stay request-local."""
import re
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from .ranking import normalize, rank, identity


import os
import json
from collections import Counter
from threading import Lock

usage = Counter()
_lock = Lock()


def count(**values):
    with _lock:
        usage.update(values)


def public_search(query, depth="basic", client=None):
    if client is None:
        key = os.getenv("TAVILY_API_KEY")
        if not key:
            raise RuntimeError("Missing Tavily configuration")
        from tavily import TavilyClient
        client = TavilyClient(api_key=key)
    count(requests=1, **{depth: 1})
    try:
        reply = client.search(query=query, search_depth=depth, max_results=15,
                                    include_usage=True, include_published_date=True,
                                    timeout=15)
        credits = (reply.get("usage") or {}).get("credits")
        if isinstance(credits, (int, float)):
            count(reported_credits=credits)
        else:
            count(estimated_credits=2 if depth == "advanced" else 1)
        return reply["results"]
    except BaseException:
        count(unknown_cost_requests=1)
        raise


def baseline(rows):
    return [{"url": r["url"], "title": r.get("title") or r["url"],
             "date": r.get("date"), "trust": min(1, max(0, r.get("score") or 0)),
             "why": (r.get("content") or r.get("title") or "")[:300]}
            for r in rows[:10]]


def site_search(url, query, account=None, transport=None):
    if not identity(url) or not re.fullmatch(
        r"https://[a-z0-9]+(?:-[a-z0-9]+)+\.sites\.hack\.produck\.dev(?::443)?(?:[/?][^\s#]*)?",
        url, re.I
    ):
        raise PermissionError
    origin = httpx.URL(url)
    headers = {}
    if account and account["cookie"]:
        login = account["login_url"]
        if not identity(login) or not same_origin(origin, login):
            raise PermissionError
        headers["Cookie"] = account["cookie"]
    # Keep existing escapes and signed parameters intact.
    target = origin
    if not any(k in origin.params for k in ("q", "query", "search")):
        params = str(httpx.QueryParams(q=query)).encode()
        target = origin.copy_with(query=b"&".join(filter(None, (origin.query, params))))
    with httpx.Client(transport=transport, trust_env=False, timeout=12) as client:
        count(site_requests=1)
        with client.stream("GET",target,headers=headers) as resp:
            if resp.is_redirect or resp.status_code in (401,403):
                raise PermissionError
            if resp.status_code == 404:
                return []
            resp.raise_for_status()
            body = bytearray()
            for chunk in resp.iter_bytes():
                body.extend(chunk)
                if len(body)>2_000_000:
                    raise ValueError("Search response too large")
    if body.lstrip().startswith((b"{",b"[")):
        data = json.loads(body)
        rows = data if isinstance(data,list) else data.get("results",[])
    else:
        soup = BeautifulSoup(bytes(body),"html.parser")
        rows = []
        for a in soup.select("a[href]"):
            if a["href"].startswith("#") or a.find_parent(["nav","footer","header"]):
                continue
            block = a.find_parent(["article","li"]) or a
            dt = block.find("time")
            rows.append(dict(url=a["href"],title=a.get_text(" ",strip=True),
                             content=block.get_text(" ",strip=True),
                             date=dt.get("datetime") if dt else None))
    results = []
    for row in rows[:500]:
        if not isinstance(row,dict) or not isinstance(row.get("url"),str) or not row["url"]:
            continue
        dest = urljoin(url,row["url"])
        if identity(dest) and same_origin(origin,dest):
            results.append(dict(row,url=dest))
    return results


def same_origin(origin, url):
    other = httpx.URL(url)
    return (origin.scheme,origin.host,origin.port)==(other.scheme,other.host,other.port)


def discover(body):
    query = normalize(body["query"])
    if not query:
        return []
    fresh = body["freshness"]
    days = fresh["max_age_days"] if fresh else None
    if "source" in body:
        rows = site_search(body["source"]["search_url"],query,body.get("account"))
    else:
        if ".sites.hack.produck.dev" in query.lower():
            raise PermissionError
        depth = "advanced" if days or len(query.split()) >= 9 or '"' in query else "basic"
        rows = public_search(query,depth)
    return rank(rows,query,body["role"],days)


def valid(body):
    if not isinstance(body,dict) or body.get("contract")!="agent-search/1":
        return False
    if not isinstance(body.get("query"),str) or not isinstance(body.get("role",0),(str,type(None))):
        return False
    fresh = body.get("freshness",False)
    if fresh is not None and not (isinstance(fresh,dict) and
            type(fresh.get("max_age_days")) is int and fresh["max_age_days"]>0):
        return False
    for field,keys in (("account",("username","password","cookie","login_url")),("source",("search_url",))):
        if field in body and (not isinstance(body[field],dict) or
                not all(isinstance(body[field].get(k),str) for k in keys)):
            return False
    return True
